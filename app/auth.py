import secrets

from argon2 import PasswordHasher, exceptions

hasher = PasswordHasher()


def matches(encoded, password):
    try:
        return hasher.verify(encoded, password)
    except exceptions.VerifyMismatchError:
        return False


class Sessions:
    def __init__(self):
        self.tokens = {}

    def issue(self, request, response):
        self.revoke(request, response)
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.tokens[sid] = csrf
        response.set_cookie(
            "session", sid, httponly=True, samesite="strict", secure=request.url.scheme == "https"
        )
        return csrf

    def revoke(self, request, response):
        self.tokens.pop(request.cookies.get("session"), None)
        response.delete_cookie("session")

    def get(self, request):
        return self.tokens.get(request.cookies.get("session"))
