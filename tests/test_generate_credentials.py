"""The credential script: hashes only in the DB, tokens in a git-ignored file, safe re-runs."""

import os
import subprocess
import sys

from app.core.security import hash_token
from tests.conftest import ROOT, TEST_DATABASE_URL

SCRIPT = ROOT / "scripts" / "generate_credentials.py"


def run(tmp_path, *extra):
    env = {**os.environ, "DATABASE_URL": TEST_DATABASE_URL}
    out = tmp_path / "creds.env"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(out), *extra],
        env=env, capture_output=True, text=True, cwd=ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    tokens = dict(
        line.split("=", 1) for line in out.read_text().splitlines() if line and not line.startswith("#")
    )
    return result, tokens


def test_creates_six_identities_with_hashed_tokens(db, tmp_path):
    db.execute("TRUNCATE credentials")
    result, tokens = run(tmp_path)

    rows = db.execute("SELECT identity, company_id, role, token_hash FROM credentials ORDER BY identity").fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("alder_feed", "alder", "feed"), ("alder_finance", "alder", "finance"),
        ("alder_operations", "alder", "operations"), ("birch_feed", "birch", "feed"),
        ("birch_finance", "birch", "finance"), ("birch_operations", "birch", "operations"),
    ]
    assert len(tokens) == 6
    stored = {r[0]: r[3] for r in rows}
    for name, token in tokens.items():
        identity = name.removeprefix("PAYLINE_TOKEN_").lower()
        assert stored[identity] == hash_token(token)
        assert token not in result.stdout  # never printed without --print


def test_rerun_keeps_tokens_and_rotate_replaces_them(db, tmp_path):
    db.execute("TRUNCATE credentials")
    _, first = run(tmp_path)
    _, second = run(tmp_path)
    assert first == second                     # re-running is harmless

    _, rotated = run(tmp_path, "--rotate")
    assert set(rotated) == set(first)
    assert all(rotated[k] != first[k] for k in first)  # every token replaced
    old_hashes = {hash_token(t) for t in first.values()}
    current = {r[0] for r in db.execute("SELECT token_hash FROM credentials")}
    assert not (old_hashes & current)          # old tokens no longer work
