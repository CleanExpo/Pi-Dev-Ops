"""Controls for UNI-3416: the active contract is resolved from the contracts, not ACTIVE.json.

ACTIVE.json keyed work ids by `<branch>@<realpath of git dir>`, a machine path, so two open
branches of one repository always conflicted on it, and a lost file read as ABSENT for a
contract that was still locked on disk. Every contract already records its identity_key and
the work id it supersedes, so the contracts themselves say which one is active.

Each test builds a real throwaway git repository and drives donectl in process.
    python3 skills/done-harness/scripts/test_donectl_resolve.py      (exit 1 on any failure)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import donectl  # noqa: E402


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True)


def make_repo(tmp):
    os.environ["HOME"] = os.path.join(tmp, "home")
    r = os.path.join(tmp, "repo")
    os.makedirs(r)
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.com")
    git(r, "config", "user.name", "t")
    open(os.path.join(r, "a.txt"), "w").write("a\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "init")
    os.chdir(r)
    out, rc = donectl.init()
    assert rc == 0, out
    return r


def locked(goal="prove resolution"):
    out, rc = donectl.start(goal)
    assert rc == 0, out
    out, rc = donectl.criteria_add("C1", "C1 holds", "true")
    assert rc == 0, out
    out, rc = donectl.lock()
    assert rc == 0 and out["contract_status"] == "LOCKED", out
    return out["work_id"]


def done(repo):
    return os.path.join(repo, ".claude", "done")


def active_path(repo):
    return os.path.join(done(repo), "ACTIVE.json")


def work_dir(repo, wid):
    return os.path.join(done(repo), "work", wid)


def edit_decision(repo):
    return donectl.preflight("Edit", {"file_path": os.path.join(repo, "a.txt")})["decision"]


def twin(repo, wid, new_id="w_" + "ab" * 6, **fields):
    """Copy a work item to a new id; `fields` overwrite contract keys."""
    shutil.copytree(work_dir(repo, wid), work_dir(repo, new_id))
    cp = os.path.join(work_dir(repo, new_id), "contract.json")
    c = json.load(open(cp))
    c.update({"work_id": new_id, "supersedes": None}, **fields)
    json.dump(c, open(cp, "w"))
    return new_id


# ------------------------------------------------------------------ the binding file is not truth

def test_deleting_active_json_leaves_the_right_contract_locked(repo):
    wid = locked()
    os.remove(active_path(repo))
    st = donectl.status()
    assert st["contract_status"] == "LOCKED" and st["work_id"] == wid, st
    assert edit_decision(repo) == "ALLOW"


def test_an_emptied_active_json_leaves_the_right_contract_locked(repo):
    wid = locked()
    json.dump({"schema": "done/1", "by_identity": {}}, open(active_path(repo), "w"))
    st = donectl.status()
    assert st["contract_status"] == "LOCKED" and st["work_id"] == wid, st


def test_a_deleted_binding_still_refuses_to_clobber_a_lock(repo):
    wid = locked()
    os.remove(active_path(repo))
    before = sorted(os.listdir(os.path.join(done(repo), "work")))
    out, rc = donectl.start("another goal")
    assert rc == 1 and out["work_id"] == wid and "LOCKED" in out["error"], out
    assert sorted(os.listdir(os.path.join(done(repo), "work"))) == before


def test_a_revision_supersedes_its_lock_without_the_binding_file(repo):
    old = locked()
    out, rc = donectl.revise("a new finish line")
    assert rc == 0 and out["supersedes"] == old, out
    os.remove(active_path(repo))
    st = donectl.status()
    assert st["work_id"] == out["work_id"] and st["contract_status"] == "DRAFT", st
    assert edit_decision(repo) == "DENY"


def test_a_second_start_on_a_draft_supersedes_it(repo):
    first, rc = donectl.start("one")
    assert rc == 0, first
    second, rc = donectl.start("two")
    assert rc == 0 and second["work_id"] != first["work_id"], second
    os.remove(active_path(repo))
    assert donectl.status()["work_id"] == second["work_id"]


def test_start_preserves_legacy_cache_without_redundant_binding_writes(repo):
    # The legacy cache file remains present for estate-tidy's move guard.
    before = open(active_path(repo), "rb").read()
    wid = locked()
    assert open(active_path(repo), "rb").read() == before
    st = donectl.status()
    assert st["work_id"] == wid and st["contract_status"] == "LOCKED", st


def test_no_contracts_and_no_binding_file_is_absent(repo):
    os.remove(active_path(repo))
    st = donectl.status()
    assert st["contract_status"] == "ABSENT" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


# --------------------------------------------------------------- several claimants fail closed

def test_two_unsuperseded_contracts_for_one_identity_fail_closed(repo):
    wid = locked()
    other = twin(repo, wid)
    st = donectl.status()
    assert st["contract_status"] == "CONFLICTED" and st["work_id"] is None, st
    assert any(wid in r and other in r for r in st["reasons"]), st
    assert edit_decision(repo) == "DENY"


def test_every_command_refuses_while_two_contracts_claim_the_identity(repo):
    wid = locked()
    twin(repo, wid)
    before = sorted(os.listdir(os.path.join(done(repo), "work")))
    for name, call in (("start", lambda: donectl.start("x")), ("lock", donectl.lock),
                       ("criteria", lambda: donectl.criteria_add("C9", "t", "true")),
                       ("refresh", donectl.refresh), ("note", lambda: donectl.note("n"))):
        out, rc = call()
        assert rc == 1 and "error" in out, (name, out)
    out, rc = donectl.verify()
    assert rc != 0 and out.get("verification_status") != "PASS", out
    assert sorted(os.listdir(os.path.join(done(repo), "work"))) == before


def test_revise_supersedes_every_claimant_and_resolves_the_conflict(repo):
    wid = locked()
    other = twin(repo, wid)
    out, rc = donectl.revise("settle which finish line holds")
    assert rc == 0, out
    assert sorted(out["supersedes"]) == sorted([wid, other]), out
    st = donectl.status()
    assert st["work_id"] == out["work_id"] and st["contract_status"] == "DRAFT", st


def test_a_supersede_cycle_fails_closed(repo):
    wid = locked()
    other = twin(repo, wid, supersedes=wid)
    cp = os.path.join(work_dir(repo, wid), "contract.json")
    c = json.load(open(cp))
    c["supersedes"] = other
    json.dump(c, open(cp, "w"))
    st = donectl.status()
    assert st["contract_status"] == "CONFLICTED" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_an_unreadable_contract_fails_closed(repo):
    # It might be this identity's newest contract; resolving around it could pick a lock it
    # superseded.
    wid = locked()
    os.makedirs(work_dir(repo, "w_" + "cd" * 6))
    open(os.path.join(work_dir(repo, "w_" + "cd" * 6), "contract.json"), "w").write("{not json")
    st = donectl.status()
    assert st["contract_status"] == "CONFLICTED" and st["work_id"] is None, st
    assert any("w_" + "cd" * 6 in r for r in st["reasons"]), st
    assert edit_decision(repo) == "DENY"
    assert wid


def test_a_contract_filed_under_another_work_id_fails_closed(repo):
    wid = locked()
    shutil.move(work_dir(repo, wid), work_dir(repo, "w_" + "ef" * 6))
    st = donectl.status()
    assert st["contract_status"] == "CONFLICTED" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_a_dangling_work_dir_symlink_fails_closed(repo):
    # Review of f1e5903d, P1: a dangling link at work/<id> was skipped as "no contract",
    # so the older lock beside it stayed LOCKED and the gate allowed edits.
    locked()
    os.symlink(os.path.join(repo, "..", "missing-newer-work"), work_dir(repo, "w_" + "de" * 6))
    st = donectl.status()
    assert st["contract_status"] == "CONFLICTED" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_a_live_work_dir_symlink_fails_closed(repo):
    wid = locked()
    outside = os.path.join(repo, "..", "outside-work")
    shutil.copytree(work_dir(repo, wid), outside)
    os.symlink(outside, work_dir(repo, "w_" + "fa" * 6))
    st = donectl.status()
    assert st["contract_status"] == "CONFLICTED" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_a_dangling_contract_json_symlink_fails_closed(repo):
    locked()
    os.makedirs(work_dir(repo, "w_" + "be" * 6))
    os.symlink(os.path.join(repo, "..", "missing.json"),
               os.path.join(work_dir(repo, "w_" + "be" * 6), "contract.json"))
    st = donectl.status()
    assert st["contract_status"] == "CONFLICTED" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_a_work_dir_without_a_contract_claims_nothing(repo):
    wid = locked()
    os.makedirs(work_dir(repo, "w_" + "12" * 6))
    st = donectl.status()
    assert st["contract_status"] == "LOCKED" and st["work_id"] == wid, st


# ------------------------------------------------------------- another identity is never chosen

def test_a_contract_for_another_branch_is_never_chosen(repo):
    wid = locked()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "contract")
    git(repo, "checkout", "-q", "-b", "other")
    st = donectl.status()
    assert st["contract_status"] == "ABSENT" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"
    assert wid


def test_a_forged_binding_to_another_identity_is_ignored(repo):
    wid = locked()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "contract")
    git(repo, "checkout", "-q", "-b", "other")
    a = json.load(open(active_path(repo)))
    a["by_identity"][donectl.identity_key(donectl.identity())] = wid
    a["default"] = wid
    json.dump(a, open(active_path(repo), "w"))
    st = donectl.status()
    assert st["contract_status"] == "ABSENT" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_a_contract_for_the_same_branch_in_another_worktree_is_never_chosen(repo):
    wid = locked()
    other_key = "main@" + os.path.realpath(os.path.join(repo, "..", "elsewhere", ".git"))
    cp = os.path.join(work_dir(repo, wid), "contract.json")
    c = json.load(open(cp))
    c["identity_key"] = other_key
    json.dump(c, open(cp, "w"))
    st = donectl.status()
    assert st["contract_status"] == "ABSENT" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_a_lock_made_for_another_identity_still_refuses(repo):
    wid = locked()
    lp = os.path.join(work_dir(repo, wid), "lock.json")
    lk = json.load(open(lp))
    lk["identity_key"] = "other@" + os.path.realpath(repo)
    json.dump(lk, open(lp, "w"))
    st = donectl.status()
    assert st["contract_status"] == "DRAFT" and "does not authorise" in " ".join(st["reasons"]), st


def test_another_identitys_contracts_do_not_conflict_with_this_one(repo):
    wid = locked()
    twin(repo, wid, identity_key="other@" + os.path.realpath(repo))
    st = donectl.status()
    assert st["contract_status"] == "LOCKED" and st["work_id"] == wid, st


def test_a_keyless_legacy_contract_never_resolves(repo):
    # 178 hand-written contracts on the PC (15/11/2026) carry no identity_key; ACTIVE.json
    # was their only identity evidence, and it is no longer read.
    wid = locked()
    cp = os.path.join(work_dir(repo, wid), "contract.json")
    c = json.load(open(cp))
    del c["identity_key"]
    json.dump(c, open(cp, "w"))
    st = donectl.status()
    assert st["contract_status"] == "ABSENT" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"


def test_a_keyless_legacy_contract_that_superseded_this_one_never_revives_it(repo):
    wid = locked()
    twin(repo, wid, supersedes=wid)
    cp = os.path.join(work_dir(repo, "w_" + "ab" * 6), "contract.json")
    c = json.load(open(cp))
    del c["identity_key"]
    json.dump(c, open(cp, "w"))
    st = donectl.status()
    assert st["contract_status"] == "ABSENT" and st["work_id"] is None, st
    assert edit_decision(repo) == "DENY"
    out, rc = donectl.start("a fresh finish line")  # ABSENT, so a fresh start recovers
    assert rc == 0 and donectl.status()["work_id"] == out["work_id"], out


def test_another_identity_cannot_supersede_this_ones_contract(repo):
    wid = locked()
    twin(repo, wid, identity_key="other@" + os.path.realpath(repo), supersedes=wid)
    st = donectl.status()
    assert st["contract_status"] == "LOCKED" and st["work_id"] == wid, st


# ------------------------------------------------------------------ the cache keeps its guard

def test_an_unparseable_active_json_is_never_overwritten(repo):
    open(active_path(repo), "w").write("{not json")
    try:
        out = donectl.start("g")
        raise AssertionError("start went ahead: %r" % (out,))
    except SystemExit:
        pass
    assert open(active_path(repo)).read() == "{not json"
    assert not os.listdir(os.path.join(done(repo), "work")), "start left a contract behind"


# ------------------------------------------------------------------ an unreadable lock is still a lock

BAD_LOCKS = ("{not json", "", "[]", "null", "{}")  # "{}": review r3, lock rewrote it


def damage_lock(repo, wid, text):
    lp = os.path.join(work_dir(repo, wid), "lock.json")
    open(lp, "w").write(text)
    return lp


def test_start_never_supersedes_an_item_whose_lock_is_unreadable(repo):
    wid = locked()
    for text in BAD_LOCKS:
        damage_lock(repo, wid, text)
        before = sorted(os.listdir(os.path.join(done(repo), "work")))
        out, rc = donectl.start("another goal")
        assert rc == 1 and out["work_id"] == wid and "LOCKED" in out["error"], (text, out)
        assert sorted(os.listdir(os.path.join(done(repo), "work"))) == before, text


def test_lock_never_overwrites_an_unreadable_lock(repo):
    wid = locked()
    for text in BAD_LOCKS:
        lp = damage_lock(repo, wid, text)
        out, rc = donectl.lock()
        assert rc == 1 and "unreadable" in out["error"], (text, out)
        assert open(lp).read() == text, text


def test_status_names_an_unreadable_lock_and_denies_mutation(repo):
    wid = locked()
    for text in BAD_LOCKS:
        damage_lock(repo, wid, text)
        st = donectl.status()
        assert st["contract_status"] == "DRAFT" and st["work_id"] == wid, (text, st)
        assert any("lock.json" in r and "unreadable" in r for r in st["reasons"]), (text, st)
        assert edit_decision(repo) != "ALLOW", text


def test_revise_recovers_from_an_unreadable_lock(repo):
    wid = locked()
    damage_lock(repo, wid, "{not json")
    out, rc = donectl.revise("a new finish line")
    assert rc == 0 and out["supersedes"] == wid, out
    assert donectl.status()["work_id"] == out["work_id"]


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    home, cwd, failed = os.environ.get("HOME"), os.getcwd(), 0
    for name, fn in tests:
        tmp = tempfile.mkdtemp(prefix="donectl-resolve-")
        try:
            fn(make_repo(tmp))
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}\n{traceback.format_exc()}")
        finally:
            os.chdir(cwd)
            if home is not None:
                os.environ["HOME"] = home
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
