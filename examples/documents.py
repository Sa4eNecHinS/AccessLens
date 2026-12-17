"""Synthetic document corpus and FastAPI app shared by both local test suites."""

import secrets

from fastapi import Depends, FastAPI, HTTPException

from .auth_server import USERS, session_app

SIZES = (2, 10, 50)
DOCUMENT_ROUTE = "/demo/documents/{document_id}"


def documents(size: int) -> dict[str, int]:
    if size not in SIZES:
        raise ValueError("unsupported fixture size")
    return {"doc_a": 101, "doc_b": 102} | {f"doc_{i}": 100 + i for i in range(3, size + 1)}


def credentials() -> dict[str, str]:
    return {user: secrets.token_urlsafe(32) for user in USERS}


def create_app(*, incorrect_acl: bool = False, size: int = 2,
               passwords: dict[str, str] | None = None) -> FastAPI:
    app, current_user = session_app(credentials() if passwords is None else passwords)
    readers = {number: {"user_a" if number % 2 else "user_b"}
               for number in documents(size).values()}
    if incorrect_acl:
        for number in readers:
            if number % 10 == 2:
                readers[number].add("user_a")  # Deliberately overbroad grant on selected objects.

    @app.get(DOCUMENT_ROUTE)
    async def read_document(document_id: int, identity: dict = Depends(current_user)) -> dict:
        if document_id not in readers:
            raise HTTPException(status_code=404, detail="Unknown synthetic document")
        if identity["user"] not in readers[document_id]:
            raise HTTPException(status_code=403, detail="Document access denied")
        return {"title": f"Synthetic document {document_id}"}

    return app
