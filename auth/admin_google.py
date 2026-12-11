"""Admin login: Google Sign-In, verified server-side, checked against an
explicit allowlist (admin_accounts table - see auth/store.py). The browser
never gets to assert "I am [REDACTED_CONTACT]" - it hands us Google's own
signed ID token, and google-auth verifies that signature against Google's
public keys before we trust the email inside it.

GOOGLE_ADMIN_CLIENT_ID (env var) is the OAuth client id created in Google
Cloud Console for this app (Credentials -> OAuth 2.0 Client ID -> Web
application), used both by the frontend's Google Sign-In button and here
to check the token's `aud` claim - see docs/deployment/access-model.md for
the Cloud Console setup this requires (a one-time, non-billable step).
"""
from __future__ import annotations
import os

class AdminGoogleAuthError(Exception):
    pass

def verify_google_id_token(id_token_str: str) -> str:
    """Returns the verified email, or raises AdminGoogleAuthError. Does NOT
    check the allowlist - that's a separate, explicit step in
    auth/service.py.AuthService.is_admin_email_allowed, so "is this a real
    Google account" and "is this account allowed to administer this study"
    stay two distinct checks."""
    client_id = os.environ.get('GOOGLE_ADMIN_CLIENT_ID', '').strip()
    if not client_id:
        raise AdminGoogleAuthError('GOOGLE_ADMIN_CLIENT_ID is not configured - admin login is disabled until it is set.')
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token as google_id_token
    try:
        claims = google_id_token.verify_oauth2_token(id_token_str, google_requests.Request(), client_id)
    except ValueError as exc:
        raise AdminGoogleAuthError(f'Invalid Google ID token: {exc}') from exc
    if not claims.get('email_verified'):
        raise AdminGoogleAuthError('Google account email is not verified.')
    email = claims.get('email', '').strip().lower()
    if not email:
        raise AdminGoogleAuthError('Google ID token did not include an email.')
    return email
