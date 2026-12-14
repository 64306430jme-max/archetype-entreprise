import os
import streamlit as st
import streamlit.components.v1 as components
from supabase import Client, create_client


def _get_secret(nom: str, fallback: str | None = None) -> str:
    """Lit un secret depuis st.secrets ou les variables d'environnement."""
    try:
        if nom in st.secrets:
            return str(st.secrets[nom])
        if fallback and fallback in st.secrets:
            return str(st.secrets[fallback])
    except Exception:
        pass
    return os.getenv(nom) or (os.getenv(fallback) if fallback else "") or ""


def creer_client_auth() -> Client:
    """Crée un client Supabase pointant vers le projet central d'authentification."""
    url = _get_secret("SUPABASE_AUTH_URL", "SUPABASE_URL")
    key = _get_secret("SUPABASE_AUTH_KEY", "SUPABASE_KEY")
    if not url or not key:
        st.error(
            "Configuration Supabase manquante : renseignez SUPABASE_AUTH_URL et "
            "SUPABASE_AUTH_KEY (ou SUPABASE_URL et SUPABASE_KEY) dans vos secrets."
        )
        st.stop()
    return create_client(url, key)


def _traiter_lien_email(supabase: Client) -> None:
    """
    Gère l'arrivée depuis un lien d'invitation ou de réinitialisation Supabase
    (y compris les liens par défaut contenant #access_token=...).
    """
    # Convertit automatiquement #access_token=... en ?access_token=... pour Streamlit
    if "auth_session" not in st.session_state:
        components.html(
            """
            <script>
            try {
                const hash = window.parent.location.hash;
                if (hash && hash.includes('access_token=')) {
                    const newUrl = window.parent.location.pathname + '?' + hash.substring(1);
                    window.parent.location.replace(newUrl);
                }
            } catch (e) {}
            </script>
            """,
            height=0,
        )

    params = st.query_params
    access_token = params.get("access_token")
    refresh_token = params.get("refresh_token")
    code = params.get("code")
    token_hash = params.get("token_hash")
    type_lien = params.get("type")

    if access_token and refresh_token and "auth_session" not in st.session_state:
        try:
            res = supabase.auth.set_session(access_token, refresh_token)
            if res and res.session and res.user:
                st.session_state["auth_session"] = res.session
                st.session_state["auth_user"] = res.user
                if type_lien in ("invite", "recovery"):
                    st.session_state["doit_definir_mdp"] = True
                st.query_params.clear()
                st.rerun()
        except Exception:
            st.warning("Le lien d'invitation ou de réinitialisation a expiré ou a déjà été utilisé.")
            st.query_params.clear()

    elif code and "auth_session" not in st.session_state:
        try:
            res = supabase.auth.exchange_code_for_session({"auth_code": code})
            if res and res.session and res.user:
                st.session_state["auth_session"] = res.session
                st.session_state["auth_user"] = res.user
                st.session_state["doit_definir_mdp"] = True
                st.query_params.clear()
                st.rerun()
        except Exception:
            st.warning("Le lien d'invitation ou de réinitialisation a expiré ou a déjà été utilisé.")
            st.query_params.clear()

    elif token_hash and type_lien and "auth_session" not in st.session_state:
        try:
            res = supabase.auth.verify_otp({"token_hash": token_hash, "type": type_lien})
            if res and res.session and res.user:
                st.session_state["auth_session"] = res.session
                st.session_state["auth_user"] = res.user
                if type_lien in ("invite", "recovery"):
                    st.session_state["doit_definir_mdp"] = True
                st.query_params.clear()
                st.rerun()
        except Exception:
            st.warning("Le lien d'invitation ou de réinitialisation est invalide ou expiré.")
            st.query_params.clear()


def _ecran_definir_mot_de_passe(supabase: Client) -> None:
    """Permet à un utilisateur invité ou réinitialisé de choisir son propre mot de passe."""
    st.markdown("### 🔐 Définir votre mot de passe")
    st.info("Bienvenue. Choisissez votre mot de passe personnel (8 caractères minimum).")

    with st.form("form_definir_mdp"):
        mdp1 = st.text_input("Nouveau mot de passe", type="password")
        mdp2 = st.text_input("Confirmer le mot de passe", type="password")
        valider = st.form_submit_button("Enregistrer mon mot de passe", type="primary")

    if valider:
        if len(mdp1) < 8:
            st.error("Le mot de passe doit contenir au moins 8 caractères.")
        elif mdp1 != mdp2:
            st.error("Les deux mots de passe ne correspondent pas.")
        else:
            try:
                session = st.session_state["auth_session"]
                supabase.auth.set_session(session.access_token, session.refresh_token)
                supabase.auth.update_user({"password": mdp1})
                st.session_state["doit_definir_mdp"] = False
                st.success("Mot de passe enregistré. Accès à la plateforme en cours...")
                st.rerun()
            except Exception as e:
                st.error(f"Impossible de mettre à jour le mot de passe : {e}")
    st.stop()


def _verifier_droit_plateforme(supabase: Client, email: str, plateforme_slug: str) -> tuple[bool, bool]:
    """Vérifie dans public.acces_plateformes si l'utilisateur est autorisé et/ou admin."""
    session = st.session_state["auth_session"]
    supabase.auth.set_session(session.access_token, session.refresh_token)

    res = (
        supabase.table("acces_plateformes")
        .select("plateforme_slug, autorise, est_admin")
        .ilike("email", email.strip().lower())
        .execute()
    )
    lignes = res.data or []

    est_admin = any(bool(r.get("est_admin")) for r in lignes)
    if est_admin:
        return True, True

    est_autorise = any(
        r.get("plateforme_slug") == plateforme_slug and bool(r.get("autorise"))
        for r in lignes
    )
    return est_autorise, False


def _deconnecter(supabase: Client) -> None:
    try:
        supabase.auth.sign_out()
    except Exception:
        pass
    for k in ("auth_session", "auth_user", "doit_definir_mdp"):
        st.session_state.pop(k, None)
    st.rerun()


def exiger_connexion(plateforme_slug: str, titre_plateforme: str = "ARCHETYPE") -> dict:
    """Point d'entrée unique à placer en haut de chaque app.py (après st.set_page_config)."""
    supabase = creer_client_auth()
    _traiter_lien_email(supabase)

    if "auth_user" not in st.session_state or "auth_session" not in st.session_state:
        st.markdown(f"## 🔒 {titre_plateforme} — Connexion")
        st.caption("Accès réservé aux utilisateurs invités.")

        tab_co, tab_oubli = st.tabs(["Se connecter", "Mot de passe oublié"])

        with tab_co:
            with st.form("form_connexion"):
                email = st.text_input("Adresse email").strip().lower()
                mdp = st.text_input("Mot de passe", type="password")
                soumettre = st.form_submit_button("Se connecter", type="primary")

            if soumettre:
                if not email or not mdp:
                    st.error("Veuillez saisir votre email et votre mot de passe.")
                else:
                    try:
                        res = supabase.auth.sign_in_with_password({"email": email, "password": mdp})
                        if res and res.session and res.user:
                            st.session_state["auth_session"] = res.session
                            st.session_state["auth_user"] = res.user
                            st.rerun()
                    except Exception:
                        st.error("Email ou mot de passe incorrect.")

        with tab_oubli:
            with st.form("form_reinit"):
                email_reinit = st.text_input("Votre adresse email").strip().lower()
                envoyer = st.form_submit_button("Recevoir un lien de réinitialisation")
            if envoyer and email_reinit:
                try:
                    supabase.auth.reset_password_for_email(email_reinit)
                    st.success("Si un compte existe pour cet email, un lien de réinitialisation a été envoyé.")
                except Exception as e:
                    st.error(f"Erreur lors de l'envoi : {e}")

        st.stop()

    if st.session_state.get("doit_definir_mdp"):
        _ecran_definir_mot_de_passe(supabase)

    user = st.session_state["auth_user"]
    email_connecte = (user.email or "").strip().lower()
    est_autorise, est_admin = _verifier_droit_plateforme(supabase, email_connecte, plateforme_slug)

    if not est_autorise:
        st.error(
            f"Votre compte ({email_connecte}) est bien connecté, mais vous n'avez pas "
            f"d'autorisation active pour la plateforme « {titre_plateforme} »."
        )
        if st.button("Se déconnecter"):
            _deconnecter(supabase)
        st.stop()

    with st.sidebar:
        role_txt = "Administrateur" if est_admin else "Utilisateur"
        st.caption(f"👤 **{email_connecte}** ({role_txt})")
        if st.button("Déconnexion", key=f"logout_{plateforme_slug}"):
            _deconnecter(supabase)

    return {
        "user_id": str(user.id),
        "email": email_connecte,
        "est_admin": est_admin,
    }
