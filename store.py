"""One transaction per commerce operation. No shared 'current user' state."""

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).parent
CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Hyderabad": (17.385, 78.4867),
    "Delhi": (28.6139, 77.209),
    "Pune": (18.5204, 73.8567),
    "Chennai": (13.0827, 80.2707),
}
Diet = Literal["veg", "eggetarian", "jain", "nonveg"]
Allergy = Literal["peanut", "shellfish", "tree_nut", "egg", "soy", "gluten", "dairy"]
passwords = PasswordHasher()


class Problem(ValueError):
    pass


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    city: str = "Bengaluru"
    diet: Diet = "veg"
    allergens: list[Allergy] = Field(default_factory=list)
    budget: int | None = Field(default=None, gt=0, le=100000)
    address: str = Field(default="City centre", min_length=1, max_length=180)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def located(self):
        self.city = self.city.title()
        if self.city not in CENTRES:
            raise ValueError("Choose one of the six supported cities.")
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Send both map coordinates.")
        return self


@contextmanager
def db(write=False):
    con = sqlite3.connect(os.getenv("TWIGGY_DB", str(ROOT / "genie.sqlite")), timeout=8)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        if write:
            con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init():
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(
          uid INTEGER PRIMARY KEY, login TEXT UNIQUE, password TEXT, profile TEXT NOT NULL,
          cart TEXT NOT NULL DEFAULT '{}', quote TEXT, conversation TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS sessions(
          digest TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(
          id TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users,
          placed REAL NOT NULL, receipt TEXT NOT NULL, cancelled INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS history ON orders(uid,placed DESC);
        """)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue(profile=None, login=None, password=None):
    login = login.casefold().strip() if login else None
    token = secrets.token_urlsafe(32)
    if profile is None:
        with db() as c:
            row = c.execute("SELECT * FROM users WHERE login=?", (login,)).fetchone()
        try:
            if not row or not passwords.verify(row["password"], password):
                raise Problem("Invalid login.")
        except VerifyMismatchError:
            raise Problem("Invalid login.") from None
        uid = row["uid"]
    elif password:
        password = passwords.hash(password)
    with db(True) as c:
        if profile is not None:
            try:
                uid = c.execute(
                    "INSERT INTO users(login,password,profile) VALUES (?,?,?)",
                    (login, password, profile.model_dump_json()),
                ).lastrowid
            except sqlite3.IntegrityError:
                raise Problem("That username is taken.") from None
        c.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        c.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (digest(token), uid, time.time() + 86400),
        )
    return {"token": token}


def identify(header):
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    with db() as c:
        row = c.execute(
            "SELECT uid FROM sessions WHERE digest=? AND expires>?",
            (digest(token), time.time()),
        ).fetchone()
    return row[0] if row else None


def account(c, uid):
    row = c.execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone()
    return (
        Profile.model_validate_json(row["profile"]),
        json.loads(row["cart"]),
        json.loads(row["quote"] or "null"),
    )


def save_profile(uid, profile):
    with db(True) as c:
        if account(c, uid)[1]:
            raise Problem("Clear your bag before changing your profile.")
        c.execute(
            "UPDATE users SET profile=?,quote=NULL,conversation='{}' WHERE uid=?",
            (profile.model_dump_json(), uid),
        )
