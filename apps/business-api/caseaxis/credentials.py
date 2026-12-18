from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

hasher = PasswordHasher()


def matches(digest, password):
    try:
        return hasher.verify(digest, password)
    except VerifyMismatchError:
        return False
