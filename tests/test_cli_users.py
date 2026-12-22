from sqlalchemy import select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from veille import cli
from veille.auth import verify_password
from veille.models import User

runner = CliRunner()


def test_users_add_then_passwd(db, monkeypatch):
    monkeypatch.setattr(cli, "get_engine", lambda: db)
    r = runner.invoke(
        cli.app,
        ["users", "add", "Ana@Example.org", "--name", "Ana B", "--admin"],
        input="correct horse battery\ncorrect horse battery\n",
    )
    assert r.exit_code == 0, r.output
    assert "Répétez le mot de passe" in r.output

    # Existing account: refused before any password prompt.
    r = runner.invoke(cli.app, ["users", "add", "ana@example.org", "--name", "Ana B"])
    assert r.exit_code != 0 and "existe déjà" in r.output and "Mot de passe" not in r.output

    r = runner.invoke(cli.app, ["users", "passwd", "ana@example.org", "--generate-password"])
    assert r.exit_code == 0, r.output
    new_password = r.output.strip().split(": ", 1)[1]
    with Session(db) as s:
        user = s.scalar(select(User))
        assert user.is_admin and verify_password(user.password_hash, new_password)


def test_users_passwd_unknown_account_fails_before_prompt(db, monkeypatch):
    monkeypatch.setattr(cli, "get_engine", lambda: db)
    r = runner.invoke(cli.app, ["users", "passwd", "nobody@example.org"])
    assert r.exit_code != 0
    assert "compte inconnu" in r.output and "Mot de passe" not in r.output
