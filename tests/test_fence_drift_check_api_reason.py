"""An unreadable source must say why. Every Vercel failure printed "API call failed", so
nightly red runs never showed whether the token, the team id or the network was at fault."""
import importlib.util
import pathlib
import urllib.error

SRC = pathlib.Path(__file__).resolve().parent.parent / "fence" / "drift_check.py"
TOKEN = "not-a-real-token"


def _load():
    spec = importlib.util.spec_from_file_location("drift_check_api_under_test", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _raising(monkeypatch, mod, exc):
    seen = []

    def fake(req, timeout=0):
        seen.append(req.full_url)
        raise exc

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake)
    return seen


def test_vercel_refusal_names_the_status_and_stays_unchecked(monkeypatch):
    mod = _load()
    monkeypatch.setenv("VERCEL_TOKEN", TOKEN)
    monkeypatch.setenv("VERCEL_TEAM_ID", " team_x \n")
    seen = _raising(monkeypatch, mod, urllib.error.HTTPError("u", 403, "Forbidden", None, None))
    domains, err = mod.vercel_domains()
    assert domains == set()
    assert err == "Vercel: API call failed (HTTP 403)"
    assert seen[0].endswith("teamId=team_x")


def test_supabase_failure_names_the_exception_type_only(monkeypatch):
    mod = _load()
    monkeypatch.setenv("SUPABASE_ACCESS_TOKEN", TOKEN)
    _raising(monkeypatch, mod, RuntimeError(f"header was Bearer {TOKEN}"))
    projects, err = mod.supabase_projects()
    assert projects == set()
    assert err == "Supabase: API call failed (RuntimeError)"
    assert TOKEN not in err


def test_unexpected_vercel_body_is_unchecked(monkeypatch):
    mod = _load()
    monkeypatch.setenv("VERCEL_TOKEN", TOKEN)
    monkeypatch.setattr(mod, "api", lambda url, tok: ({"error": {}}, ""))
    assert mod.vercel_domains() == (set(), "Vercel: API call failed (unexpected response)")
