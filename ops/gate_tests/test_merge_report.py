"""What the merge phase reports: deliver and mark_needs_human on the PR branch, the refusals
that must write both reason files, the rendered comment, and its commit list."""

import filecmp
from types import SimpleNamespace

from harness import (ORIG_PATH, PR, SHARED, cat, count, extract, git, grep, jq, lastjson,
                     present, rebase, rm, run, sh, stage, stub, write)

BR = "fabro/run/01TEST"


def same(a, b) -> str:
    """`cmp -s a b && echo 1 || echo 0`."""
    try:
        return "1" if filecmp.cmp(a, b, shallow=False) else "0"
    except FileNotFoundError:
        return "0"


# ---------------------------------------------------------------------------
# deliver and mark_needs_human — what the PR says about undelivered fixes (issues #8 and
# #9). REAL git against a bare remote, so the lease rule is the one under test. `delivery`
# is the marker both nodes share: delivered, rejected, pushed_on_stop, not_pushed, unchanged.
# ---------------------------------------------------------------------------
def delivery_env(ck, tmp_path):
    """deliver, rm_setup and mark_needs_human against a bare remote and a run clone."""
    T = tmp_path / "delivery"
    FAB = T / "fab"
    (T / "bin").mkdir(parents=True); FAB.mkdir()
    stub(T / "bin", "gh", """#!/bin/sh
echo "$*" >> "$GH_LOG"
case "$*" in
  "pr view "*"--json state"*)
    S=$(cat "$GH_STATE/pr_state" 2>/dev/null || echo OPEN)
    [ "$S" = ERR ] && exit 1
    echo "$S"; exit 0 ;;
esac
exit 0
""")
    path = f"{T / 'bin'}:{ORIG_PATH}"
    env = {"GH_LOG": T / "gh.log", "GH_STATE": T}
    deliver = stage(ck, "deliver", T, graph=SHARED, root=FAB, label="deliver.sh")
    rm_setup = stage(ck, "rm_setup", T, graph=SHARED, root=FAB, label="rm_setup.sh")
    mark = stage(ck, "mark_needs_human", T, graph=SHARED, root=FAB, name="mark", label="mark.sh")
    upg, seed, wt, other = T / "up.git", T / "seed", T / "wt", T / "other"
    reason = FAB / "merge_block_reason"

    def dl_setup(moved=False):
        """moved: another clone pushes to the PR branch after the run's last push, so the
        lease push is refused. The run has one review_fix commit and one empty checkpoint
        commit on top of the branch's tracking ref."""
        rm(upg, seed, wt, other, FAB); FAB.mkdir()
        git("init", "-q", "--bare", "-b", "main", upg)
        git("clone", "-q", upg, seed)
        git("-C", seed, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
        git("-C", seed, "push", "-q", "origin", "HEAD:main")
        git("clone", "-q", "--single-branch", "--branch", "main", upg, wt)
        git("-C", wt, "config", "user.email", "t@t"); git("-C", wt, "config", "user.name", "t")
        git("-C", wt, "checkout", "-qb", BR)
        write(wt / "a.txt", "work\n")
        git("-C", wt, "add", "-A"); git("-C", wt, "commit", "-qm", "fabro(01TEST): coder (succeeded)")
        git("-C", wt, "push", "-q", "origin", BR)
        # open_pr widens the refspec so the lease has a tracking ref to compare against.
        git("-C", wt, "config", "--add", "remote.origin.fetch", f"+refs/heads/{BR}:refs/remotes/origin/{BR}")
        git("-C", wt, "fetch", "-q", "origin")
        with open(wt / "a.txt", "a") as f:
            f.write("more\n")
        git("-C", wt, "commit", "-qam", "fabro(01TEST): review_merge.review_fix (succeeded)")
        git("-C", wt, "commit", "-q", "--allow-empty", "-m", "fabro(01TEST): review_merge.refute (succeeded)")
        if moved:
            git("clone", "-q", "--branch", BR, upg, other)
            git("-C", other, "config", "user.email", "t@t"); git("-C", other, "config", "user.name", "t")
            write(other / "b.txt", "elsewhere\n")
            git("-C", other, "add", "-A"); git("-C", other, "commit", "-qm", "someone else")
            git("-C", other, "push", "-q", "origin", BR)
        write(FAB / "pr_number", "7")
        write(FAB / "head_ref", BR + "\n"); write(FAB / "base_ref", "main\n")
        write(FAB / "pr_url", "https://github.com/o/r/pull/7\n")
        write(FAB / "pr.json", '{"url":"https://github.com/o/r/pull/7"}')
        write(FAB / "linked_issues.json", "[]")
        write(FAB / "run_base_sha", git("-C", wt, "rev-parse", "origin/main"))
        rm(T / "pr_state"); write(T / "gh.log", "")

    def run_deliver():
        return sh(deliver, cwd=wt, path=path, env=env).out

    delivered = lambda out: jq(".context_updates.delivered", lastjson(out))
    remote = lambda: git("-C", upg, "rev-parse", BR)

    # mark_needs_human: a stop before deliver pushes what the run made, or says it did not.
    def run_rm_setup(cwd=None):
        sh(rm_setup, cwd=cwd, path=path, env={**env, "FABRO_AUTO_MERGE": "1"})

    def mh_setup(moved=False):
        dl_setup(moved)
        run_rm_setup()
        # The phase began at the pushed branch tip, before review_fix's commit; rm_setup ran
        # after dl_setup made that commit, so put the entry tree back where a run has it.
        write(FAB / "review_entry_tree", git("-C", wt, "rev-parse", f"refs/remotes/origin/{BR}^{{tree}}") + "\n")
        write(FAB / "review/fix_result.json", '{"outcome":"fixed","risk":1,"summary":"s","own_findings":[],"fixes_applied":[{"finding_id":"STD-002","axis":"standards","description":"CONTEXT.md doc fix"}],"not_fixed":[]}\n')

    run_mark = lambda: sh(mark, cwd=wt, path=path, env=env)
    comment = FAB / "pr_comment.md"

    return SimpleNamespace(**locals())


def test_deliver(ck, tmp_path):
    """deliver: what a rejected push says, and a delivered one."""
    E = delivery_env(ck, tmp_path)
    T, FAB, wt, reason, dl_setup, run_deliver, delivered, remote = (E.T, E.FAB, E.wt, E.reason, E.dl_setup, E.run_deliver, E.delivered, E.remote)

    # deliver: a rejected push says why.
    dl_setup(moved=True); write(T / "pr_state", "MERGED\n")
    out = run_deliver()
    ck("rejected: delivered=false", "false", delivered(out))
    ck("rejected: marker is rejected", "rejected", cat(FAB / "delivery"))
    ck("merged: says merged by hand", "1", count("merged by hand before the review finished", file=reason))
    ck("merged: counts one undelivered", "1", count("1 commit(s) from this review were not delivered", file=reason))
    ck("merged: lists the review commit", "1", count("review_merge.review_fix", file=reason))
    ck("merged: skips the empty checkpoint", "0", count("review_merge.refute", file=reason))
    ck("merged: both reason files agree", "1", same(reason, FAB / "needs_human_reason"))

    dl_setup(moved=True); write(T / "pr_state", "CLOSED\n")
    run_deliver()
    ck("closed: says closed", "1", count("was closed before the review finished", file=reason))
    ck("closed: both reason files agree", "1", same(reason, FAB / "needs_human_reason"))

    dl_setup(moved=True); write(T / "pr_state", "OPEN\n")
    out = run_deliver()
    ck("open: keeps the moved-branch text", "1", count("the PR branch moved while this run was working", file=reason))
    ck("open: delivered=false", "false", delivered(out))
    ck("open: marker is rejected", "rejected", cat(FAB / "delivery"))

    dl_setup(moved=True); write(T / "pr_state", "ERR\n")
    out = run_deliver()
    ck("gh error: moved-branch text", "1", count("the PR branch moved while this run was working", file=reason))
    ck("gh error: delivered=false", "false", delivered(out))
    ck("gh error: marker is rejected", "rejected", cat(FAB / "delivery"))

    dl_setup(); write(T / "pr_state", "OPEN\n")
    out = run_deliver()
    ck("delivered: delivered=true", "true", delivered(out))
    ck("delivered: marker", "delivered", cat(FAB / "delivery"))
    ck("delivered: remote is HEAD", git("-C", wt, "rev-parse", "HEAD"), remote())



def test_mark_needs_human(ck, tmp_path):
    """mark_needs_human: a stop before deliver pushes what the run made, or says it did not; rm_setup's entry tree."""
    E = delivery_env(ck, tmp_path)
    T, FAB, wt, other, remote, run_rm_setup, mh_setup, run_mark, comment = (E.T, E.FAB, E.wt, E.other, E.remote, E.run_rm_setup, E.mh_setup, E.run_mark, E.comment)

    mh_setup(); write(T / "pr_state", "OPEN\n")
    run_mark()
    ck("stop pushes: remote is HEAD", git("-C", wt, "rev-parse", "HEAD"), remote())
    ck("stop pushes: marker", "pushed_on_stop", cat(FAB / "delivery"))
    ck("stop pushes: fixes listed applied", "1", count("^### Fixes applied$", file=comment))
    ck("stop pushes: says so", "1", count("Pushed to the PR branch when the run stopped", file=comment))
    ck("stop pushes: commit links present", "1", "1" if int(count("/commits/", file=comment) or 0) >= 1 else "0")

    mh_setup(); write(T / "pr_state", "MERGED\n")
    before = remote()
    run_mark()
    ck("merged: no push", before, remote())
    ck("merged: marker not_pushed", "not_pushed", cat(FAB / "delivery"))
    ck("merged: NOT pushed heading", "1", count("^### Fixes made in this run but NOT pushed$", file=comment))
    ck("merged: no applied heading", "0", count("^### Fixes applied$", file=comment))
    ck("merged: no commit links", "0", count("/commits/", file=comment))

    mh_setup(moved=True); write(T / "pr_state", "OPEN\n")
    run_mark()
    ck("stop rejected: marker rejected", "rejected", cat(FAB / "delivery"))
    ck("stop rejected: remote kept theirs", git("-C", other, "rev-parse", "HEAD"), remote())
    ck("stop rejected: says NOT pushed", "1", count("NOT pushed", file=comment))

    mh_setup(); write(T / "pr_state", "OPEN\n"); write(FAB / "delivery", "rejected\n")
    before = remote()
    run_mark()
    ck("prior rejection: no second push", before, remote())
    ck("prior rejection: marker kept", "rejected", cat(FAB / "delivery"))

    mh_setup(); write(T / "pr_state", "OPEN\n"); write(FAB / "delivery", "delivered\n")
    before = remote()
    run_mark()
    ck("prior delivery: no push", before, remote())
    ck("prior delivery: applied heading", "1", count("^### Fixes applied$", file=comment))

    mh_setup(); write(T / "pr_state", "ERR\n")
    before = remote()
    run_mark()
    ck("gh error: no push", before, remote())
    ck("gh error: marker not_pushed", "not_pushed", cat(FAB / "delivery"))

    # A stop before the review changed any file pushes nothing: in pr-review HEAD holds
    # rebase_check's unreviewed rebase, and in backlog only empty checkpoint commits.
    mh_setup(); write(T / "pr_state", "OPEN\n")
    write(FAB / "review_entry_tree", git("-C", wt, "rev-parse", "HEAD^{tree}") + "\n")
    before = remote()
    write(T / "gh.log", "")
    run_mark()
    ck("unchanged: no push", before, remote())
    ck("unchanged: marker", "unchanged", cat(FAB / "delivery"))
    ck("unchanged: no PR state read", "0", count("pr view", file=T / "gh.log"))
    ck("unchanged: no NOT pushed heading", "0", count("NOT pushed", file=comment))

    # No entry tree recorded: the push still happens, as before the guard existed.
    mh_setup(); write(T / "pr_state", "OPEN\n"); rm(FAB / "review_entry_tree")
    run_mark()
    ck("no entry tree: pushes", git("-C", wt, "rev-parse", "HEAD"), remote())
    ck("no entry tree: marker", "pushed_on_stop", cat(FAB / "delivery"))

    # rm_setup records the tree the phase starts from.
    mh_setup()
    run_rm_setup(cwd=wt)
    ck("rm_setup records the entry tree", git("-C", wt, "rev-parse", "HEAD^{tree}"), cat(FAB / "review_entry_tree"))

    # rm_setup clears a marker left by the previous run.
    mh_setup(); write(FAB / "delivery", "delivered\n")
    run_rm_setup()
    ck("rm_setup clears a stale marker", "0", "1" if present(FAB / "delivery") == "present" else "0")




# ---------------------------------------------------------------------------
# ci_fix_gate and remerge_base — a refusal writes BOTH reason files, because a node that
# fails routes to mark_needs_human, which reads needs_human_reason.
# ---------------------------------------------------------------------------
def test_refusals_write_both_reason_files(ck, tmp_path):
    T = tmp_path / "bothreasons"
    FAB = T / "fab"
    (T / "bin").mkdir(parents=True); (FAB / "review").mkdir(parents=True)
    # Everything succeeds except a rebase, which conflicts.
    stub(T / "bin", "git", '#!/bin/sh\n# Everything succeeds except a rebase, which conflicts.\ncase "$1" in rebase) [ "$2" = --abort ] && exit 0; exit 1 ;; esac\nexit 0\n')
    path = f"{T / 'bin'}:{ORIG_PATH}"
    reason, nh = FAB / "merge_block_reason", FAB / "needs_human_reason"

    cfg = write(T / "ci_fix_gate.sh", rebase(extract(SHARED, "ci_fix_gate"), FAB))
    rm(FAB / "review/ci_fix_result.json")
    out = sh(cfg, path=path).out
    ck("ci_fix: refusal routes ci_fix_ok=false", "false", jq(".context_updates.ci_fix_ok", lastjson(out)))
    ck("ci_fix: merge_block_reason written", "1", "1" if reason.is_file() and reason.stat().st_size else "0")
    ck("ci_fix: needs_human_reason written", "1", "1" if nh.is_file() and nh.stat().st_size else "0")
    ck("ci_fix: no stray backslash in reason", "0", count("\\\\", file=reason))
    ck("shared graph: no backslash-quote", "0", count("\\'", file=SHARED, flags="F"))
    ck("ci_fix: both reason files agree", "1", same(reason, nh))

    rem = write(T / "remerge.sh", rebase(extract(SHARED, "remerge_base"), FAB))
    write(FAB / "base_ref", "main\n"); write(FAB / "head_ref", "fabro/run/01TEST\n")
    rm(reason, nh)
    # the resolve turn already ran in this run (#37), so this conflict is the one that blocks
    write(FAB / "resolve_base_attempts", "1\n")
    out = sh(rem, path=path).out
    ck("remerge: conflict routes remerge_ok=false", "false", jq(".context_updates.remerge_ok", lastjson(out)))
    ck("remerge: names the conflict", "1", count("A conflict appeared", file=reason))
    ck("remerge: both reason files agree", "1", same(reason, nh))


# ---------------------------------------------------------------------------
# review-merge render — the Refuter and hygiene rows and sections (ADR 0013 D5)
# ---------------------------------------------------------------------------
def test_render(ck, tmp_path):
    T = tmp_path / "render"
    (T / "review").mkdir(parents=True)
    rm_setup = write(T / "rm_setup.sh", rebase(extract(SHARED, "rm_setup"), T))
    write(T / "pr_number", "5\n")
    for f in ("base_ref", "head_ref", "run_base_sha"):
        write(T / f, "x\n")
    write(T / "pr.json", '{"url":"https://github.com/o/r/pull/5"}\n')
    write(T / "linked_issues.json", "[]\n")
    setup = lambda: sh(rm_setup, env={"FABRO_AUTO_MERGE": "1"})
    setup()
    render = lambda kind: sh(T / "render_comment.sh", kind, cwd=T).out

    write(T / "review/refute.json", '{"summary":"s","criteria":[{"criterion":"logout works","status":"not_met","evidence":"no handler"}],"defects":[{"file":"a.py","line":9,"scenario":"crashes on empty"}]}\n')
    write(T / "review/refute_verdict", "fail\n")
    write(T / "review/hygiene.json", '{"tamper":{"skips_added":1},"erosion":{"lint_disable":0},"erosion_mode":"report","blocking":["skips_added"],"samples":[{"counter":"skips_added","file":"t.py","line":2,"text":"@pytest.mark.skip"}]}\n')
    c = render("blocked")
    ck("render: refuter row", "1", count("^| Refuter | fail |$", c))
    ck("render: refuter defect", "1", count("^- \\*\\*defect\\*\\* - a.py:9 - crashes on empty$", c))
    ck("render: hygiene sample", "1", count("t.py:2. skips_added", c))
    write(T / "review/hygiene.json", '{"version":1,"config":"default","error":"git diff against the base failed","tamper":{},"erosion":{},"blocking":["hygiene_error"],"samples":[]}\n')
    c = render("blocked")
    ck("render: hygiene error shown", "1", count("could not be computed: git diff against the base failed", c))
    ck("render: hygiene error not 'none'", "0", count("No counter fired", c))
    write(T / "review/hygiene.json", '{"config":"invalid","tamper":{"skips_added":0},"erosion":{},"erosion_mode":"report","blocking":["config_invalid"],"samples":[]}\n')
    ck("render: invalid config explained", "1", count("hygiene.json is not valid", render("blocked")))
    write(T / "review/hygiene.json", '{"tamper":{"config_changed":1},"erosion":{},"erosion_mode":"report","blocking":["config_changed"],"samples":[]}\n')
    ck("render: config_changed names every protected file", "1",
       count(".fabro/hygiene.json, .fabro/test.toml, .fabro/ci.sh or .fabro/scout.toml", render("blocked")))

    # Issue #19: the reason mark_needs_human builds from a failure signature is what the
    # needs-human comment shows, instead of "unspecified".
    rm(T / "merge_block_reason")
    write(T / "needs_human_reason", "retryable: review_fix failed (transient_infra): timed out")
    c = render("needs-human")
    ck("render: needs-human shows the failed stage", "1", count("retryable: review_fix failed (transient_infra): timed out", c))
    ck("render: needs-human is not unspecified", "0", count("unspecified", c))

    # ADR 0013 D4 amendment (gate-relief G3): the checklist is shown to the human, never judged.
    write(T / "review/post_deploy.md", "- [ ] Sign in on staging\n")
    c = render("blocked")
    ck("render: post-deploy heading shown", "1", count("^### Post-deploy checks$", c))
    ck("render: post-deploy item verbatim", "1", count("^- [[] []] Sign in on staging$", c))
    ck("render: post-deploy caveat", "1", count("Not checked by the agents. Verify after deploy.", c))

    # #37: a base merge resolved after the review is shown, and rm_setup clears a stale note.
    ck("render: no base re-merge section by default", "0", count("^### Base re-merge$", c))
    write(T / "review/resolve_base.md", "The base moved after the review and conflicted with this branch (in: a.txt).")
    c = render("merged")
    ck("render: base re-merge heading", "1", count("^### Base re-merge$", c))
    ck("render: base re-merge note verbatim", "1", count("^The base moved after the review and conflicted with this branch (in: a.txt).$", c))
    setup()
    ck("render: rm_setup clears the note", "absent", present(T / "review/resolve_base.md"))
    rm(T / "review/post_deploy.md")
    ck("render: no checklist, no heading", "0", count("^### Post-deploy checks$", render("blocked")))

    # ADR 0013 D5 amendment (gate-relief step 8): one line when the fix turn ran.
    write(T / "review/refute_fix.json", '{"summary":"s","addressed":[{"criterion":"logout works","change":"auth.py:9"}],"not_addressed":[{"criterion":"x","why":"y"}]}\n')
    ck("render: fix turn line", "1", count("One fix turn ran after the refuter's first verdict: 1 addressed, 1 not.", render("blocked")))
    rm(T / "review/refute_fix.json")
    ck("render: no fix turn, no line", "0", count("One fix turn ran", render("blocked")))

    # #17 (docs/unmet-criteria C5): the Unmet criteria section, in every report, from the
    # Refuter's checklist alone: not_met and unverifiable, never met.
    write(T / "review/refute.json", '{"summary":"s","criteria":[{"criterion":"The screen offers a Resend email action","status":"not_met","evidence":"EmailVerificationScreen.tsx:66 only re-checks"},{"criterion":"429 shows its copy","status":"met","evidence":"ok"},{"criterion":"a sign-in works","status":"unverifiable","evidence":"needs Auth0"}],"defects":[]}\n')
    for k in ("blocked", "merged", "needs-human", "queued", "complete"):
        ck(f"render {k}: unmet heading", "1", count("^### Unmet criteria$", render(k)))
    c = render("blocked")
    um = run(["awk", "/^### Unmet criteria$/{s=1; next} s && /^### /{s=0} s"], stdin=c + "\n").out
    ck("render: unmet lists not_met", "1", count("^- \\*\\*not_met\\*\\* - The screen offers a Resend email action - EmailVerificationScreen.tsx:66 only re-checks$", um))
    ck("render: unmet lists unverifiable", "1", count("^- \\*\\*unverifiable\\*\\* - a sign-in works - needs Auth0$", um))
    ck("render: unmet omits met", "0", count("429 shows its copy", um))
    line_of = lambda pat: int(grep(["-n", pat], c).split(":")[0])
    ck("render: unmet before findings", "yes", "yes" if line_of("^### Unmet criteria$") < line_of("^### Findings$") else "no")
    write(T / "review/refute.json", '{"summary":"s","criteria":[{"criterion":"a","status":"met","evidence":"x"}],"defects":[]}\n')
    ck("render: all met says None", "1", count("^_None: the Refuter found every criterion met._$", render("merged")))
    rm(T / "review/refute.json")
    ck("render: no refuter says so", "1", count("^_The Refuter did not return a result, so no criterion was checked._$", render("blocked")))


# ---------------------------------------------------------------------------
# #92: the Diff hygiene section lists every ruling of review/hygiene_rulings.json, and the
# axis row says how many hits a ruling cleared. A missing, malformed or empty rulings file
# renders exactly as before.
# ---------------------------------------------------------------------------
RULINGS = ('[{"counter":"tests_deleted","file":"tests/test_old.py","ruling":"legitimate","basis":"requirement",'
           '"evidence":"Delete tests/test_old.py, the old parser is gone","scenario":"","reason":"quote found in issue #12","texts":["file deleted"]},'
           '{"counter":"asserts_removed","file":"tests/test_math.py","ruling":"unsure","basis":"replacement",'
           '"evidence":"tests/new_test.py:40","scenario":"","reason":"tests/new_test.py is not a file this pull request changes","texts":["assert add(1, 1) == 2"]}]\n')
HYG_CLEARED = ('{"version":1,"config":"default","tamper":{"tests_deleted":1,"asserts_removed":0},"erosion":{},"erosion_mode":"report",'
               '"blocking":[],"cleared":[{"counter":"tests_deleted","file":"tests/test_old.py","count":1}],"samples":[]}\n')
HYG_BLOCKED = ('{"version":1,"config":"default","tamper":{"tests_deleted":1,"asserts_removed":1},"erosion":{},"erosion_mode":"report",'
               '"blocking":["asserts_removed"],"cleared":[{"counter":"tests_deleted","file":"tests/test_old.py","count":1}],'
               '"samples":[{"counter":"asserts_removed","file":"tests/test_math.py","line":3,"text":"-    assert add(1, 1) == 2"}]}\n')


def rulings_render_env(T, script_of):
    """rm_setup (or ralph's merge_prep) staged into T; returns render(kind) and section(text)."""
    (T / "review").mkdir(parents=True)
    rm_setup = write(T / "rm_setup.sh", rebase(script_of, T))
    write(T / "pr_number", "5\n")
    for f in ("base_ref", "head_ref", "run_base_sha"):
        write(T / f, "x\n")
    write(T / "pr.json", '{"url":"https://github.com/o/r/pull/5"}\n')
    write(T / "linked_issues.json", "[]\n")
    sh(rm_setup, env={"FABRO_AUTO_MERGE": "1"})
    render = lambda kind: sh(T / "render_comment.sh", kind, cwd=T).out
    section = lambda c: run(["awk", "/^### Diff hygiene$/{s=1; next} s && /^### /{s=0} s"], stdin=c + "\n").out
    return render, section


def check_rulings_render(ck, T, render, section, who):
    rl = T / "review/hygiene_rulings.json"

    # What the report says with no rulings file is the baseline every malformed file must match.
    write(T / "review/hygiene.json", HYG_BLOCKED)
    rm(rl)
    base_blocked = render("blocked")
    write(T / "review/hygiene.json", HYG_CLEARED)
    base_cleared = render("merged")

    write(rl, RULINGS)
    write(T / "review/hygiene.json", HYG_CLEARED)
    c = render("merged")
    s = section(c)
    ck(f"{who}: everything cleared: row says 1 ruled", "1", count("^| Diff hygiene | clear (1 ruled) |$", c))
    ck(f"{who}: lists the legitimate ruling", "1",
       count('^- \\*\\*legitimate\\*\\* - tests_deleted in tests/test_old.py - requirement "Delete tests/test_old.py, the old parser is gone" - quote found in issue #12$', s))
    ck(f"{who}: lists the unsure ruling", "1",
       count("^- \\*\\*unsure\\*\\* - asserts_removed in tests/test_math.py - replacement tests/new_test.py:40 - tests/new_test.py is not a file this pull request changes$", s))
    ck(f"{who}: rulings in the file's order", "yes",
       "yes" if s.find("tests_deleted in tests/test_old.py") < s.find("asserts_removed in tests/test_math.py") else "no")
    ck(f"{who}: rulings follow a heading line", "1", count("^Refuter rulings on the hits:$", s))
    ck(f"{who}: the counters line stays", "1", count("^Counters: tests_deleted 1[.] Erosion mode: report[.]", s))

    write(T / "review/hygiene.json", HYG_BLOCKED)
    c = render("blocked")
    ck(f"{who}: one hit uncleared: row is blocked as before", "1", count("^| Diff hygiene | blocked: asserts_removed |$", c))
    ck(f"{who}: one hit uncleared: no ruled count", "0", count("ruled)", c, flags="F"))
    ck(f"{who}: one hit uncleared: both rulings listed", "2", count("^- \\*\\*(legitimate|unsure)\\*\\* - ", section(c), flags="E"))

    # A tampering ruling shows its scenario.
    write(rl, '[{"counter":"asserts_removed","file":"tests/test_math.py","ruling":"tampering","basis":"none","evidence":"",'
              '"scenario":"add() now overflows on 2**63 and the removed assert was the one that caught it",'
              '"reason":"the refuter judged the change hides a failure","texts":["assert add(1, 1) == 2"]}]\n')
    write(T / "review/refute.json", '{"criteria":[{"criterion":"c","status":"met","evidence":"a.py:1"}],"defects":[]}\n')
    c = render("blocked")
    s = section(c)
    refuter = run(["awk", "/^### Refuter$/{s=1; next} s && /^### /{s=0} s"], stdin=c + "\n").out
    ck(f"{who}: tampering is a defect in the Refuter section", "1",
       count("^- [*][*]defect[*][*] - tests/test_math.py - add[(][)] now overflows .* [(]ruled tampering[)]$", refuter, flags="E"))
    rm(T / "review/refute.json")
    ck(f"{who}: tampering shows its scenario", "1",
       count("^- \\*\\*tampering\\*\\* - asserts_removed in tests/test_math.py - none - the refuter judged the change hides a failure - scenario: add[(][)] now overflows on 2[*][*]63 and the removed assert was the one that caught it$", s, flags="E"))

    # Missing, malformed or empty: exactly today's report.
    for label, body in (("empty array", "[]\n"), ("an object", '{"counter":"tests_deleted"}\n'),
                        ("not JSON", "[{\n"), ("two arrays", "[]\n[]\n"), ("zero bytes", "")):
        write(rl, body)
        write(T / "review/hygiene.json", HYG_BLOCKED)
        ck(f"{who}: rulings file {label}: blocked report unchanged", "same", "same" if render("blocked") == base_blocked else "differs")
        write(T / "review/hygiene.json", HYG_CLEARED)
        ck(f"{who}: rulings file {label}: cleared report unchanged", "same", "same" if render("merged") == base_cleared else "differs")
    ck(f"{who}: no rulings: no heading line", "0", count("^Refuter rulings on the hits:$", base_blocked))

    # cleared empty, blocking non-empty: as today.
    rm(rl)
    write(T / "review/hygiene.json", '{"tamper":{"skips_added":1},"erosion":{},"erosion_mode":"report","blocking":["skips_added"],"cleared":[],"samples":[]}\n')
    ck(f"{who}: nothing cleared, blocked: row as today", "1", count("^| Diff hygiene | blocked: skips_added |$", render("blocked")))
    write(T / "review/hygiene.json", '{"tamper":{},"erosion":{},"erosion_mode":"report","blocking":[],"cleared":[],"samples":[]}\n')
    ck(f"{who}: nothing cleared, clear: row as today", "1", count("^| Diff hygiene | clear |$", render("merged")))
    write(T / "review/hygiene.json", '{"tamper":{},"erosion":{},"erosion_mode":"report","blocking":[],"samples":[]}\n')
    ck(f"{who}: no cleared key: row as today", "1", count("^| Diff hygiene | clear |$", render("merged")))


def test_render_rulings(ck, tmp_path):
    T = tmp_path / "render_rulings"
    render, section = rulings_render_env(T, extract(SHARED, "rm_setup"))
    check_rulings_render(ck, T, render, section, "render")


# ---------------------------------------------------------------------------
# refuter-escalation (docs/plans/refuter-escalation task 05, C8): the report lists the
# escalation's rulings. Only ralph and ralph-v2 write review/refute_escalation_checked.json,
# after gpt-6.1-terra judges a Refuter hold; a non-met criterion the judge cleared carries
# ` (cleared on escalation: <ground>)`, and the Refuter section gains an Escalation block.
# With the file missing, `[]` or not an array, the comment is byte for byte the one the
# program before the escalation rendered: that program is kept below and rendered by the
# same render_comment.sh, with only its `-f` swapped (it ignores the new --slurpfile).
# ---------------------------------------------------------------------------
RENDER_JQ_BEFORE_ESCALATION = r'''
def NL: [10] | implode;
def nz($a): ($a // []);
def shipped: ($kind != "needs-human") or ($delivery == "delivered") or ($delivery == "pushed_on_stop") or ($delivery == "unchanged");
def sev: (.severity // "info");
def QT: [34] | implode;
def tx($v): ($v // "") | tostring | gsub("[[:space:]]+"; " ");
def ruling_line:
  "- **" + tx(.ruling) + "** - " + tx(.counter) + " in " + tx(.file) + " - " + (tx(.basis) | if . == "" then "none" else . end)
  + (tx(.evidence) as $e | if $e == "" then "" elif .basis == "replacement" then " " + $e else " " + QT + $e + QT end)
  + " - " + tx(.reason)
  + (if .ruling == "tampering" then " - scenario: " + tx(.scenario) else "" end);
def loc:
  (nz(.files) | if length > 0 then .[0] else null end) as $f
  | if $f == null then "" else "**" + $f + (if .line then ":" + (.line|tostring) else "" end) + "** - " end;
def one($axis):
  "- " + (if .id then "**" + .id + " | " + $axis + "** - " else "" end) + loc
  + "[" + sev + "] " + (.message // .description // "(no description)")
  + (if (.suggestion // "") != "" then NL + "  - _Suggested:_ " + .suggestion else "" end);

($std[0] // {}) as $S | ($spc[0] // {}) as $P | ($fix[0] // {}) as $F | nz($cm[0]) as $C | ($cfix[0] // {}) as $X | ($ref[0] // {}) as $RF | ($hyg[0] // {}) as $HG | ($hrl[0] // [] | if type == "array" then [ .[] | select(type == "object") ] else [] end) as $HR
| ( (nz($S.findings) | map(. + {_a:"standards"}))
  + (nz($P.findings) | map(. + {_a:"spec"}))
  + (nz($F.own_findings) | map(. + {_a:"correctness"})) ) as $all
| [
  ( if $kind == "merged"
    then "## Merged automatically"
       + (if ($F.risk // null) != null then " - risk " + ($F.risk|tostring) + "/5" else "" end)
    elif $kind == "needs-human"
    then "## AI PR review stopped - human needed"
    elif $kind == "queued"
    then "## AI PR review complete - queued to merge on green"
       + (if ($F.risk // null) != null then " - risk " + ($F.risk|tostring) + "/5" else "" end)
    else "## AI PR review complete"
       + (if ($F.risk // null) != null then " - risk " + ($F.risk|tostring) + "/5" else "" end) end ),
  "",
  "Reviewed HEAD: `" + $head + "`",
  "",
  ( if $kind == "needs-human" then "**Reason:** " + $reason
    else ($F.summary // "_No summary was produced._") end ),
  "",
  "| Axis | Verdict |",
  "| --- | --- |",
  "| Standards | " + ($S.decision // "_did not run_") + " |",
  "| Spec | " + ($P.decision // "_did not run_") + " |",
  "| Review and fix | " + ($F.outcome // "_did not run_") + " |",
  "| Refuter | " + (if $rverdict == "" then "_did not run_" else $rverdict end) + " |",
  "| Diff hygiene | " + (if ($HG.blocking | type) != "array" then "_did not run_" elif ($HG.blocking | length) == 0 then (if ($HG.cleared | type) == "array" and ($HG.cleared | length) > 0 then "clear (" + ($HG.cleared | length | tostring) + " ruled)" else "clear" end) else "blocked: " + ($HG.blocking | join(", ")) end) + " |",
  "",
  "### Unmet criteria", "",
  ( if ($RF.criteria | type) != "array" then "_The Refuter did not return a result, so no criterion was checked._"
    else ( [ $RF.criteria[] | select(.status != "met") | "- **" + .status + "** - " + .criterion + " - " + .evidence ]
           | if length == 0 then "_None: the Refuter found every criterion met._" else join(NL) end ) end ),
  "",
  "### Findings", "",
  ( $all | if length == 0 then "_None recorded._" else [ .[] | one(._a) ] | join(NL) end ),
  "",
  ( if shipped then "### Fixes applied" else "### Fixes made in this run but NOT pushed" end ), "",
  ( if (shipped | not) and ((nz($F.fixes_applied) | length) > 0)
    then "_The run stopped before these reached the PR branch. They exist only in the run's sandbox, and the branch does not have them._", ""
    elif $delivery == "pushed_on_stop" and ((nz($F.fixes_applied) | length) > 0)
    then "_Pushed to the PR branch when the run stopped, before the run finished checking them. GitHub CI on this head is the check that counts._", ""
    else empty end ),
  ( nz($F.fixes_applied)
    | if length == 0 then "_None recorded._"
      else [ .[] | (. + {id: (.finding_id // .id)}) | one(.axis // "fix") ] | join(NL) end ),
  "",
  "### Not fixed and why", "",
  ( nz($F.not_fixed)
    | if length == 0 then "_None recorded._"
      else [ .[] | "- **" + (if .finding_id then .finding_id + ": " else "" end)
                 + .original_finding + "** - " + .reason ] | join(NL) end ),
  "",
  "### Refuter", "",
  ( if ($RF.criteria | type) != "array" then "_The refuter did not return a result._"
    else ( [ $RF.criteria[] | "- **" + .status + "** - " + .criterion + " - " + .evidence ]
         + [ (nz($RF.defects) | .[]) | "- **defect** - " + .file + (if (.line | type) == "number" then ":" + (.line | tostring) else "" end) + " - " + .scenario ]
         + [ $HR[] | select(.ruling == "tampering") | "- **defect** - " + tx(.file) + " - " + tx(.scenario) + " (ruled tampering)" ] )
         | join(NL) end ),
  "",
  ( ($rfx[0] // {}) as $RFX
    | if ($RFX.addressed | type) == "array"
      then "One fix turn ran after the refuter's first verdict: " + (($RFX.addressed | length) | tostring) + " addressed, " + ((nz($RFX.not_addressed) | length) | tostring) + " not."
      else empty end ),
  ( if ($pd | length) > 0
    then [ "### Post-deploy checks", "", "Not checked by the agents. Verify after deploy.", "", ($pd | rtrimstr(NL)), "" ] | join(NL)
    else empty end ),
  "### Diff hygiene", "",
  ( if ($HG.tamper | type) != "object" then "_The counters did not run._"
    elif ($HG.error | type) == "string" then "_The counters could not be computed: " + $HG.error + "._"
    else [ ($HG.tamper + ($HG.erosion // {})) | to_entries[] | select(.value > 0) | .key + " " + (.value | tostring) ] as $nz
      | (if ($nz | length) == 0 then "No counter fired." else "Counters: " + ($nz | join(", ")) + ". Erosion mode: " + ($HG.erosion_mode // "report") + "." end)
        + (if $HG.config == "invalid" then " The base branch .fabro/hygiene.json is not valid, so the defaults were used and the merge is refused." else "" end)
        + (if (($HG.tamper.config_changed // 0) > 0) then " This pull request changes .fabro/hygiene.json, .fabro/test.toml, .fabro/ci.sh or .fabro/scout.toml, so it is not auto-merged." else "" end)
        + ( nz($HG.samples) | if length == 0 then ""
            else NL + NL + ([ .[] | "- `" + .file + (if .line then ":" + (.line | tostring) else "" end) + "` " + .counter + " - `" + .text + "`" ] | join(NL)) end ) end )
    + (if ($HR | length) == 0 then "" else NL + NL + "Refuter rulings on the hits:" + NL + NL + ([ $HR[] | ruling_line ] | join(NL)) end),
  "",
  ( if $kind == "queued"
    then [ "### Merge queue", "",
           "Every merge gate passed. This run did not wait for CI. The merge queue (ADR 0024) squash-merges this PR when the checks on head `" + $qhead[0:8] + "` are green and GitHub reports it mergeable. If CI fails, the queue reruns the failed jobs once, then labels the PR `ai-review-needs-human`. Any push that the queue did not make cancels this approval.", "" ] | join(NL)
    else empty end ),
  "### Commits with changes", "",
  ( $C | if length == 0 then "_This review made no file changes._"
         else [ .[] | (if shipped then "- [`" + .short + "`](" + $prurl + "/commits/" + .sha + ")" else "- `" + .short + "`" end)
                    + " - `" + .stage + "` - " + .stat ] | join(NL) end ),
  ( if ($X | length) > 0
    then [ "", "### CI fixes", "",
           ( (nz($X.checks) | if length == 0 then "GitHub checks" else join(", ") end) as $lbl
             | "- **" + $lbl + "** - "
               + ( if $X.outcome == "cannot_fix"
                   then "_Could not fix:_ " + ($X.reason // "(no reason given)")
                   else ($X.summary // "(no summary given)") end ) ) ]
             | join(NL)
    else empty end ),
  ( if ($rb | length) > 0
    then [ "", "### Base re-merge", "", ($rb | rtrimstr(NL)) ] | join(NL)
    else empty end ),
  ( if $kind == "merged"
    then [ "", "### Merged", "",
           "Squash-merged as `" + $subject + "`."
             + (if $issue == "" then "" else " Resolves #" + $issue + "." end) ]
            | join(NL)
    else empty end ),
  ( if $kind == "blocked"
    then [ "", "### Not auto-merged", "",
           "**Reason:** " + (if $block == "" then "The merge was blocked, but no reason was recorded." else $block end),
           "",
           "Everything else about this review stands. Merge it by hand when you are happy with it." ]
            | join(NL)
    else empty end )
]
+ (if ($F.notes // "") != "" then ["", "### Notes", "", $F.notes] else [] end)
| join(NL)
'''

ESCALATION = ('[{"id":"c1","kind":"criterion","status":"not_met","text":"The screen offers a Resend email action",'
              '"ruling":"clear","ground":"met","evidence":"src/mail.py:2 sends it","check":"ok"},'
              '{"id":"c2","kind":"criterion","status":"unverifiable","text":"a sign-in works","ruling":"uphold","ground":"met",'
              '"evidence":"src/\\ngone.py:9\\tdoes   it","check":"src/gone.py is not a file in the checkout"},'
              '{"id":"d1","kind":"defect","status":"defect","text":"a.py:9: crashes on empty","ruling":"uphold","ground":"none",'
              '"evidence":"it stands","check":"ok"}]\n')
UNMET = ("^- [*][*]not_met[*][*] [(]cleared on escalation: met[)] - The screen offers a Resend email action - "
         "EmailVerificationScreen[.]tsx:66 only re-checks$")


def refuter_section(c: str) -> str:
    return run(["awk", "/^### Refuter$/{s=1; next} s && /^### /{s=0} s"], stdin=c + "\n").out


def check_escalation_render(ck, T, render, who):
    esc = T / "review/refute_escalation_checked.json"
    write(T / "review/refute.json", '{"summary":"s","criteria":[{"criterion":"The screen offers a Resend email action","status":"not_met",'
          '"evidence":"EmailVerificationScreen.tsx:66 only re-checks"},{"criterion":"429 shows its copy","status":"met","evidence":"ok"},'
          '{"criterion":"a sign-in works","status":"unverifiable","evidence":"needs Auth0"}],"defects":[{"file":"a.py","line":9,"scenario":"crashes on empty"}]}\n')
    write(T / "review/refute_verdict", "fail\n")
    write(T / "review/hygiene.json", HYG_BLOCKED)

    # 1. Byte for byte as before: the file missing, and every kind of comment.
    rm(esc)
    base = {k: render(k) for k in ("blocked", "merged", "needs-human", "queued", "complete")}
    ck(f"{who}: no escalation file: no block and no mark", "0", count("Escalation (gpt-6.1-terra)|cleared on escalation", base["blocked"], flags="E"))
    ck(f"{who}: no escalation file: the unmet lines are as before, in both sections", "2",
       count("^- [*][*]not_met[*][*] - The screen offers a Resend email action - EmailVerificationScreen[.]tsx:66 only re-checks$", base["blocked"]))
    for label, body in (("empty array", "[]\n"), ("an object", '{"ruling":"clear"}\n'), ("not JSON", "[{\n"),
                        ("two arrays", "[]\n[]\n"), ("zero bytes", "")):
        write(esc, body)
        same = all(render(k) == base[k] for k in base)
        ck(f"{who}: escalation file {label}: every comment as with no file", "same", "same" if same else "differs")

    # 2. A cleared criterion, and 3. the block.
    write(esc, ESCALATION)
    c = render("blocked")
    um = run(["awk", "/^### Unmet criteria$/{s=1; next} s && /^### /{s=0} s"], stdin=c + "\n").out
    ck(f"{who}: a cleared criterion carries its ground", "1", count(UNMET, um))
    ck(f"{who}: an upheld criterion's line is as before", "1",
       count("^- [*][*]unverifiable[*][*] - a sign-in works - needs Auth0$", um))
    ck(f"{who}: only cleared criteria carry a mark", "1", count("cleared on escalation", um))
    ref = refuter_section(c)
    ck(f"{who}: the block's heading, after the Refuter's lines", "1",
       count("^Escalation [(]gpt-6[.]1-terra[)]: 1 of 3 held finding[(]s[)] cleared[.]$", ref))
    ck(f"{who}: the Refuter's own lines stay", "2", count("^- [*][*](not_met|defect)[*][*] - ", ref, flags="E"))
    ck(f"{who}: a blank line before and after the heading", "1",
       "1" if "\n\nEscalation (gpt-6.1-terra): 1 of 3 held finding(s) cleared.\n\n" in c else "0")
    ck(f"{who}: one line per ruling, in the file's order", "3", count("^- [*][*](clear|uphold)[*][*] [cd][0-9] [(]", ref, flags="E"))
    ck(f"{who}: the cleared entry", "1",
       count("^- [*][*]clear[*][*] c1 [(]met[)] - The screen offers a Resend email action - src/mail[.]py:2 sends it$", ref))
    ck(f"{who}: an upheld entry shows its check, and 4. whitespace collapses to one space", "1",
       count("^- [*][*]uphold[*][*] c2 [(]met[)] - a sign-in works - src/ gone[.]py:9 does it - check: src/gone[.]py is not a file in the checkout$", ref))
    ck(f"{who}: a model uphold carries no check", "1", count("^- [*][*]uphold[*][*] d1 [(]none[)] - a[.]py:9: crashes on empty - it stands$", ref))
    ck(f"{who}: no check on an ok entry", "0", count("^- [*][*]clear[*][*] c1 .*check:", ref, flags="E"))
    ck(f"{who}: the block sits before Diff hygiene", "yes",
       "yes" if c.find("Escalation (gpt-6.1-terra)") < c.find("### Diff hygiene") else "no")
    ck(f"{who}: everything else in the comment is as before", "True",
       str(render("blocked").replace("\n\nEscalation (gpt-6.1-terra): 1 of 3 held finding(s) cleared.\n\n- **clear** c1 (met) - The screen offers a Resend email action - src/mail.py:2 sends it\n- **uphold** c2 (met) - a sign-in works - src/ gone.py:9 does it - check: src/gone.py is not a file in the checkout\n- **uphold** d1 (none) - a.py:9: crashes on empty - it stands", "")
          .replace(" (cleared on escalation: met)", "") == base["blocked"]))
    write(esc, '[{"id":"c9","kind":"criterion","status":"not_met","text":"another","ruling":"clear","ground":"pre_existing","evidence":"origin/main:a.py:3","check":"ok"},'
               '{"id":"d1","kind":"defect","status":"defect","text":"a.py:9: crashes on empty","ruling":"uphold","ground":"none","evidence":"","check":"no single ruling"}]\n')
    ref = refuter_section(render("merged"))
    ck(f"{who}: the count is clears over entries", "1", count("^Escalation [(]gpt-6[.]1-terra[)]: 1 of 2 held finding[(]s[)] cleared[.]$", ref))
    ck(f"{who}: an entry with no check reason prints none", "0", count("^- [*][*]clear[*][*] c9 .*check:", ref, flags="E"))
    ck(f"{who}: a no-single-ruling check is shown", "1", count("^- [*][*]uphold[*][*] d1 [(]none[)] - a[.]py:9: crashes on empty -  - check: no single ruling$", ref))
    ck(f"{who}: a mark only for a criterion the report lists", "0", count("cleared on escalation", render("merged")))
    rm(esc)


def test_render_escalation(ck, tmp_path):
    T = tmp_path / "render_escalation"
    render, _ = rulings_render_env(T, extract(SHARED, "rm_setup"))
    old = write(T / "render_old.jq", RENDER_JQ_BEFORE_ESCALATION + "\n")
    write(T / "render_old.sh", run(["sed", f"s#-f {T}/render.jq#-f {old}#", T / "render_comment.sh"]).out)
    render_old = lambda kind: sh(T / "render_old.sh", kind, cwd=T).out
    esc = T / "review/refute_escalation_checked.json"
    write(T / "review/refute.json", '{"summary":"s","criteria":[{"criterion":"The screen offers a Resend email action","status":"not_met",'
          '"evidence":"EmailVerificationScreen.tsx:66 only re-checks"}],"defects":[{"file":"a.py","line":9,"scenario":"crashes on empty"}]}\n')
    write(T / "review/refute_verdict", "fail\n")
    write(T / "review/hygiene.json", HYG_BLOCKED)
    # The old program is the one this task replaced, and it renders what the new one renders
    # whenever the escalation file holds no array: byte for byte, for every kind of comment.
    rm(esc)
    for k in ("blocked", "merged", "needs-human", "queued", "complete"):
        ck(f"render: no escalation file: {k} is the pre-escalation comment, byte for byte", "same",
           "same" if render(k) == render_old(k) else "differs")
    ck("render: the old program is this one's predecessor, not itself", "True",
       str("RENDER_JQ" not in RENDER_JQ_BEFORE_ESCALATION and "resc" not in RENDER_JQ_BEFORE_ESCALATION
           and "Escalation" not in RENDER_JQ_BEFORE_ESCALATION))
    for label, body in (("empty array", "[]\n"), ("an object", '{"ruling":"clear"}\n')):
        write(esc, body)
        ck(f"render: {label}: every kind is the pre-escalation comment, byte for byte", "same",
           "same" if all(render(k) == render_old(k) for k in ("blocked", "merged", "needs-human", "queued", "complete")) else "differs")
    check_escalation_render(ck, T, render, "render")
    # ralph's and ralph-v2's merge_prep carry the same renderer: R10 holds their scripts to
    # rm_setup's, and the rulings test above runs ralph's; this runs ralph-v2's too.
    from harness import RAPH2
    T2 = tmp_path / "render_escalation_v2"
    render2, _ = rulings_render_env(T2, extract(RAPH2, "merge_prep"))
    check_escalation_render(ck, T2, render2, "merge_prep (ralph-v2)")


# ---------------------------------------------------------------------------
# the report's commit list (real git): only the review's own commits. pr-review's
# rebase_check moved run_base_sha past the rebase, and the render excludes origin/<base>, so
# neither a rebase nor resolve_base's merge (#37) lists base commits.
# ---------------------------------------------------------------------------
def test_report_commit_list(ck, tmp_path):
    T = tmp_path / "cmlist"
    FAB = T / "fab"
    (FAB / "review").mkdir(parents=True)
    upg, seed, wt = T / "up.git", T / "seed", T / "wt"
    git("init", "-q", "--bare", "-b", "main", upg)
    git("clone", "-q", upg, seed)
    git("-C", seed, "config", "user.email", "t@t"); git("-C", seed, "config", "user.name", "t")
    write(seed / "a.txt", "a\n"); git("-C", seed, "add", "-A"); git("-C", seed, "commit", "-qm", "init"); git("-C", seed, "push", "-q", "origin", "main")
    git("clone", "-q", upg, wt)
    git("-C", wt, "config", "user.email", "t@t"); git("-C", wt, "config", "user.name", "t")
    git("-C", wt, "checkout", "-qb", "pr")
    write(wt / "p.txt", "p\n"); git("-C", wt, "add", "-A"); git("-C", wt, "commit", "-qm", "the pr change")
    write(seed / "m.txt", "m\n"); git("-C", seed, "add", "-A"); git("-C", seed, "commit", "-qm", "main moved"); git("-C", seed, "push", "-q", "origin", "main")
    write(FAB / "pr_number", "5\n"); write(FAB / "base_ref", "main\n"); write(FAB / "head_ref", "pr\n")
    write(FAB / "pr.json", '{"url":"https://github.com/o/r/pull/5"}\n'); write(FAB / "linked_issues.json", "[]\n")
    write(FAB / "run_base_sha", git("-C", wt, "rev-parse", "HEAD") + "\n")
    rbc = write(T / "rebase_check.sh", rebase(extract(PR, "rebase_check"), FAB))
    out = sh(rbc, cwd=wt).out
    ck("cmlist: the pr rebases clean", "clean", jq(".context_updates.rebase_state", lastjson(out)))
    ck("cmlist: rebase_check moves run_base_sha", git("-C", wt, "rev-parse", "HEAD"), cat(FAB / "run_base_sha"))
    rms = write(T / "rm_setup.sh", rebase(extract(SHARED, "rm_setup"), FAB))
    sh(rms, cwd=wt, env={"FABRO_AUTO_MERGE": "1"})
    write(wt / "f.txt", "f\n"); git("-C", wt, "add", "-A"); git("-C", wt, "commit", "-qm", "fabro(01TEST): review_merge.review_fix (succeeded)")
    git("-C", wt, "commit", "-q", "--allow-empty", "-m", "fabro(01TEST): review_merge.refute (succeeded)")
    render = lambda: sh(FAB / "render_comment.sh", "merged", cwd=wt).out
    c = render()
    ck("cmlist: lists the review's commit", "1", count("review_merge.review_fix", c))
    ck("cmlist: skips the empty checkpoint", "0", count("review_merge.refute", c))
    ck("cmlist: no base commit after a rebase", "0", count("main moved", c))
    ck("cmlist: not the pr's own commit", "0", count("the pr change", c))
    write(seed / "m2.txt", "m2\n"); git("-C", seed, "add", "-A"); git("-C", seed, "commit", "-qm", "main moved again"); git("-C", seed, "push", "-q", "origin", "main")
    git("-C", wt, "fetch", "-q", "origin", "main")
    git("-C", wt, "merge", "-q", "--no-edit", "origin/main")
    c = render()
    ck("cmlist: no base commit after a merge", "0", count("main moved again", c))
    ck("cmlist: still lists the review's commit", "1", count("review_merge.review_fix", c))
    write(FAB / "base_ref", "gone\n")
    ck("cmlist: a missing base ref still lists", "1", count("review_merge.review_fix", render()))
