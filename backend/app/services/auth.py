import os
from typing import Dict, Any
from fastapi import Request
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from app.errors import APIError

request_adapter = google_requests.Request()


def get_auth_status() -> bool:
    return True


def get_current_user(request: Request) -> Dict[str, Any]:
    auth_header = request.headers.get("Authorization")

    if not auth_header:
        raise APIError(401, "UNAUTHENTICATED", "Missing Authorization header")

    parts = auth_header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise APIError(
            401,
            "UNAUTHENTICATED",
            "Invalid Authorization header format. Expected 'Bearer <token>'",
        )

    token = parts[1]
    project_id = (os.getenv("FIREBASE_PROJECT_ID") or "").strip()
    if not project_id:
        raise APIError(500, "INTERNAL", "FIREBASE_PROJECT_ID is not configured")

    try:
        claims = id_token.verify_firebase_token(
            token,
            request_adapter,
            audience=project_id,
        )
        return {
            "uid": claims.get("user_id") or claims.get("sub"),
            "name": claims.get("name"),
            "email": claims.get("email"),
            "picture": claims.get("picture"),
            "provider": claims.get("firebase", {}).get("sign_in_provider", "unknown"),
        }
    except Exception:
        raise APIError(401, "UNAUTHENTICATED", "Invalid or expired token")
