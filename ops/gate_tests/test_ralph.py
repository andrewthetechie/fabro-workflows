"""ralph (docs/ralph): the Iteration workflow's command nodes. Each is extracted from ralph's
own graph and rebased onto its own scratch directory; the edge checks read the parsed graph
rather than the text, because a wrong route is invisible to `fabro validate`."""


import json
import re
import sys
import time
import tomllib

from harness import (ORIG_PATH, RAPH, RAPH2, REPO_ROOT, SHARED, WF, cat, count, edges, extract, git,
                     grep, head1, jq, jq_n, lastjson, mkreadok, present, rebase, rm,
                     routing_check, run, run_files, sh, rm_glob, stage, stub, syntax_ok, which,
                     write)

ENTRY_GH = """#!/bin/sh
case "$1 $2" in
  "pr view")     echo '{"number":7,"title":"t","body":"b","url":"https://x/pull/7","state":"OPEN","isCrossRepository":false,"headRefName":"feat","baseRefName":"main","headRefOid":"abc","labels":[],"closingIssuesReferences":[]}' ;;
  "issue list")  case "$*" in *needs-triage*) echo '[{"number":5,"title":"x"}]' ;; *) echo '[]' ;; esac ;;
esac
exit 0
"""
ENTRY_FC = """#!/bin/sh
echo 'FABRO-CODE LEAKED TO STDOUT'
case "$1" in index) printf 'ok\\n' > "$FABRO_TEST_STATE" ;; esac
exit 0
"""


def stage_r(ck, node, T, root=None):
    return stage(ck, node, T, graph=RAPH, root=root, label=f"{node} (ralph)")


def ctx(j, key):
    return jq(f".context_updates.{key}", j)


def keep_only(d, name):
    """`find d -mindepth 1 -maxdepth 1 ! -name name -exec rm -rf {} +`."""
    d.mkdir(parents=True, exist_ok=True)
    for p in d.iterdir():
        if p.name != name:
            rm(p)


def bare_and_repo(origin, repo, files):
    """A bare origin whose HEAD is main, and a main-branch repository that pushed to it."""
    git("init", "-q", "--bare", origin)
    git("-C", origin, "symbolic-ref", "HEAD", "refs/heads/main")
    git("init", "-q", "-b", "main", repo)
    git("-C", repo, "config", "user.email", "t@t"); git("-C", repo, "config", "user.name", "t")
    for name, text in files.items():
        p = write(repo / name, text)
        if name.endswith(".sh"):
            p.chmod(0o755)
    git("-C", repo, "add", "-A"); git("-C", repo, "commit", "-qm", "base")
    git("-C", repo, "remote", "add", "origin", origin)
    git("-C", repo, "push", "-q", "origin", "main")


def append(p, text):
    with open(p, "a") as f:
        f.write(text)


def test_ralph_prep(ck, tmp_path):
    RP = tmp_path / "ralph-prep-repo"
    for sub in ("repo", "bin", "sb"):
        (RP / sub).mkdir(parents=True)
    git("-C", RP / "repo", "init", "-q", "-b", "main", ".")
    git("-C", RP / "repo", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
    stub(RP / "bin", "gh", ENTRY_GH)
    stub(RP / "bin", "fabro-code", ENTRY_FC)
    stub(RP / "repo/.fabro", "setup.sh", "#!/bin/sh\ntrue\n")
    prep = write(RP / "prep.sh", rebase(extract(RAPH, "prep"), RP / "sb"))
    ok, err = syntax_ok(prep)
    if not ok:
        ck.fail("prep (ralph) is not valid POSIX sh", err)
    sb = RP / "sb"

    def rp_prep(body):
        rm(sb); sb.mkdir()
        write(sb / "issue.json", jq_n('{number:12,title:"t",body:$b,labels:[]}', "--arg", "b", body) + "\n")
        sh(prep, cwd=RP / "repo", path=f"{RP / 'bin'}:{ORIG_PATH}", env={"FABRO_TEST_STATE": sb / "code_index", "FABRO_AGENT_GUIDE": ""})

    rp_prep("Intro line.\n\n## Task map\n\n- first: the parser\n- second: the caller\n\n## Notes\nignored")
    ck("prep: task-map.md is the section", "2", count("^- ", file=sb / "task-map.md"))
    ck("prep: task-map.md stops at the next heading", "0", count("ignored", file=sb / "task-map.md"))
    rp_prep("No map here, just prose.")
    ck("prep: no Task map writes no file", "absent", present(sb / "task-map.md"))
    ck("prep: phase starts pre", "pre", cat(sb / "phase"))
    ck("prep: five counters", "0|0|0|0|0", "|".join(cat(sb / f) for f in ("iterations", "post_iterations", "refute_visits", "final_fix_attempts", "plan_attempts")))
    write(sb / "loop_exhausted", "x"); write(sb / "progress.md", "x")
    rp_prep("No map here, just prose.")
    ck("prep: clears loop_exhausted", "absent", present(sb / "loop_exhausted"))
    ck("prep: clears progress.md", "absent", present(sb / "progress.md"))


def test_ralph_plan_gate(ck, tmp_path):
    T = tmp_path / "ralph-plan"
    gate = stage_r(ck, "plan_gate", T)
    mkreadok(T, "ok1")

    def setup(task_list):
        for p in list(T.glob("*.json")) + [T / "plan_attempts"]:
            rm(p)
        write(T / "task_list.json", jq("._io.visit=$v", task_list, args=["--arg", "v", "ok1"], raw=False, pipe=True) + "\n")

    def task(i, title):
        return jq_n('{id:$i,title:$t,body:"b",acceptance:["a"],files:[],covers:["c"],context:"## Plan\n1. path:1-2 do it"}', "--arg", "i", i, "--arg", "t", title)

    st = {}

    def go():
        r = sh(gate)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    status = lambda: ctx(st["j"], "plan_status")
    lst = lambda tasks, disp="ready", summary="s": jq_n("{disposition:$d,summary:$s,contradictions:[],tasks:$t}", "--arg", "d", disp, "--arg", "s", summary, "--argjson", "t", tasks)

    setup(lst("[" + ",".join([task("t1", "A"), task("t2", "B"), task("t3", "C")]) + "]"))
    go()
    ck("pg ready: exits 0", "0", st["rc"])
    ck("pg ready: routes ready", "ready", status())
    ck("pg ready: three tasks", "3", jq("length", file=T / "tasks.json", raw=False))
    ck("pg ready: source stamped", "plan", jq(".[0].source", file=T / "tasks.json"))
    ck("pg ready: round 0", "0", jq(".[0].round", file=T / "tasks.json"))
    ck("pg ready: status open", "open", jq(".[0].status", file=T / "tasks.json"))
    ck("pg ready: misses 0", "0", jq(".[0].misses", file=T / "tasks.json"))
    ck("pg ready: task_index 0", "0", cat(T / "task_index"))
    ck("pg ready: remainder empty", "0", jq("length", file=T / "remainder.json", raw=False))
    ck("pg ready: no stuck reason", "absent", present(T / "stuck_reason.md"))
    ck("pg ready: one routing object", "1", count("context_updates", st["out"]))

    setup(lst("[" + ",".join(task(f"t{i}", f"T{i}") for i in range(1, 11)) + "]")); go()
    ck("pg ten: eight in tasks.json", "8", jq("length", file=T / "tasks.json", raw=False))
    ck("pg ten: two in the remainder", "2", jq("length", file=T / "remainder.json", raw=False))
    ck("pg ten: remainder keeps titles", "T9|T10", jq('[.[].title] | join("|")', file=T / "remainder.json"))

    setup(lst("[" + task("t1", "A") + "," + task("t1", "B") + "]")); go()
    ck("pg duplicate id: first attempt exits 1", "1", st["rc"])
    ck("pg duplicate id: counter 1", "1", cat(T / "plan_attempts"))
    go()
    ck("pg duplicate id: second attempt exits 0", "0", st["rc"])
    ck("pg duplicate id: routes invalid", "invalid", status())

    setup(jq_n('{disposition:"ready",summary:"s",contradictions:[],tasks:[]}')); go()
    ck("pg ready with no tasks: first attempt exits 1", "1", st["rc"])
    go()
    ck("pg ready with no tasks: invalid", "invalid", status())

    setup(jq_n('{disposition:"contradiction",summary:"Resend needs a backend the issue rules out.",\n  contradictions:[{criterion:"The screen offers a \\"Resend email\\" action",non_goal:"No backend changes",needed_surface:"a backend that calls the Auth0 resend API"}],\n  tasks:[]}'))
    go()
    ck("pg contradiction: exits 0", "0", st["rc"])
    ck("pg contradiction: routes", "contradiction", status())
    ck("pg contradiction: return source", "plan", jq(".source", file=T / "return.json"))
    ck("pg contradiction: return why", "a backend that calls the Auth0 resend API", jq(".items[0].why", file=T / "return.json"))
    q = ctx(st["j"], "triage_questions")
    ck("pg contradiction: questions name it", "1", count("Resend email action (conflicts with: No backend changes)", q, pipe=True))
    ck("pg contradiction: no quote in questions", "0", count('\\"', q, pipe=True))
    ck("pg contradiction: no tasks written", "absent", present(T / "tasks.json"))

    setup(jq_n('{disposition:"contradiction",summary:"s",contradictions:[],tasks:[]}')); go()
    ck("pg empty contradiction: retries", "1", st["rc"])

    setup(jq_n('{disposition:"needs_human",summary:"blocked by #1278",contradictions:[],tasks:[]}')); go()
    ck("pg needs_human: routes", "needs_human", status())
    ck("pg needs_human: writes reason", "blocked by #1278", cat(T / "stuck_reason.md"))

    setup(jq_n('{disposition:"redundant",summary:"s",contradictions:[],tasks:[]}')); go()
    ck("pg redundant: routes", "redundant", status())

    # No receipt for this visit: invalid, and the retry names the submit tool.
    setup(jq_n("{disposition:\"ready\",summary:\"s\",contradictions:[],tasks:$t}", "--argjson", "t", "[" + task("t1", "A") + "]"))
    write(T / "task_list.json", jq("{disposition,summary,contradictions,tasks}", file=T / "task_list.json", args=["-c"], raw=False))
    go()
    ck("pg no receipt: first attempt exits 1", "1", st["rc"])
    ck("pg no receipt: names submit", "1", count("submit tool", st["out"]))


def test_ralph_plan_gate_size(ck, tmp_path):
    """Issues #96, #98: the planner declares `tests` per Task; plan_gate records the Tasks over
    the limit of 8 in plan_size.json, and plan_review_gate sends them back to be split."""
    T = tmp_path / "ralph-plan-size"
    gate = stage_r(ck, "plan_gate", T)
    mkreadok(T, "ok1")
    st = {}

    def task(i, tests=None):
        t = jq_n('{id:$i,title:("Title " + $i),body:"b",acceptance:["a"],files:[],covers:["c"],context:"## Plan\n1. path:1-2 do it"}', "--arg", "i", i)
        if tests is None:
            return t
        return jq_n("$t + {tests: $n}", "--argjson", "t", t, "--argjson", "n", json.dumps(tests))

    def go(tasks):
        for p in list(T.glob("*.json")) + [T / "plan_attempts"]:
            rm(p)
        body = jq_n("{disposition:\"ready\",summary:\"s\",contradictions:[],checks:[],tasks:$t}", "--argjson", "t", "[" + ",".join(tasks) + "]")
        write(T / "task_list.json", jq("._io.visit=$v", body, args=["--arg", "v", "ok1"], raw=False, pipe=True) + "\n")
        r = sh(gate)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    size = lambda f: jq(f, file=T / "plan_size.json")

    go([task("t1", 3), task("t2", 22), task("t3", 8)])
    ck("pg size: exits 0", "0", st["rc"])
    ck("pg size: still ready", "ready", ctx(st["j"], "plan_status"))
    ck("pg size: the limit is 8", "8", size(".limit_tests"))
    ck("pg size: one Task at 22 tests is listed", "t2|Title t2|22", size('.oversized | map(.id + "|" + .title + "|" + (.tests | tostring)) | join(",")'))
    ck("pg size: and only it (8 is not over)", "1", size(".oversized | length"))
    ck("pg size: plan_oversized is published", "1", ctx(st["j"], "plan_oversized"))
    ck("pg size: stderr names the Task and its count", "1", count("plan: 1 Task(s) over the size limit of 8 test functions: t2 (22); plan_review_gate sends them back to be split", st["out"], flags="F"))
    ck("pg size: one routing object", "1", count("context_updates", st["out"]))
    ck("pg size: the Task keeps its tests in tasks.json", "22", jq(".[1].tests", file=T / "tasks.json"))

    go([task("t1", 8), task("t2", 0), task("t3", 5)])
    ck("pg size ok: an empty list", "0", size(".oversized | length"))
    ck("pg size ok: the file is still written", "8", size(".limit_tests"))
    ck("pg size ok: plan_oversized 0", "0", ctx(st["j"], "plan_oversized"))
    ck("pg size ok: nothing on stderr about size", "0", count("size limit", st["out"], flags="F"))

    go([task("t1"), task("t2", 9), task("t3", "many")])
    ck("pg size: a Task with no tests counts as 0, a non-number as 0", "t2", size('[.oversized[].id] | join(",")'))
    ck("pg size: and plan_oversized counts one", "1", ctx(st["j"], "plan_oversized"))

    go([task(f"t{i}", 1) for i in range(1, 9)] + [task("t9", 30)])
    ck("pg size remainder: a Task past the first eight is not listed", "0", size(".oversized | length"))
    ck("pg size remainder: it is in the remainder", "t9", jq(".[0].id", file=T / "remainder.json"))
    ck("pg size remainder: plan_oversized 0", "0", ctx(st["j"], "plan_oversized"))

    # Non-ready statuses publish 0.
    write(T / "task_list.json", jq("._io.visit=$v", jq_n('{disposition:"redundant",summary:"s",contradictions:[],tasks:[]}'), args=["--arg", "v", "ok1"], raw=False, pipe=True) + "\n")
    ck("pg size redundant: plan_oversized 0", "0", ctx(lastjson(sh(gate).out), "plan_oversized"))

    # The KEEP path (a repair turn that wrote nothing valid) leaves the first pass's file alone.
    go([task("t1", 22)])
    write(T / "plan_size.json", jq_n('{limit_tests:8,oversized:[{id:"keep",title:"k",tests:99}]}') + "\n")
    write(T / "plan_review/previous_task_list.json", "{}\n")
    write(T / "task_list.json", jq_n('{disposition:"ready",summary:"s",contradictions:[],tasks:[]}') + "\n")
    rm(T / "plan_attempts")
    sh(gate)
    r = sh(gate)
    ck("pg size keep: the first plan stands", "ready", ctx(lastjson(r.out), "plan_status"))
    ck("pg size keep: plan_size.json is untouched", "keep", size(".oversized[0].id"))
    ck("pg size keep: plan_oversized 0", "0", ctx(lastjson(r.out), "plan_oversized"))


def test_ralph_plan_gate_coverage(ck, tmp_path):
    """Issue #74 (shadow): plan_gate counts the acceptance criteria no Task's `covers` (or
    `checks`) quotes, writes plan_coverage.json and publishes plan_uncovered. It routes
    nothing on it; a parse failure publishes -1; the KEEP path keeps the first pass's count.
    The script is byte-identical in ralph-v2 (R10), so these cases cover both arms."""
    T = tmp_path / "ralph-plan-coverage"
    gate = stage_r(ck, "plan_gate", T)
    mkreadok(T, "ok1")
    st = {}
    BODY = ("## Summary\nx\n\n## Acceptance criteria\n"
            "- The gate writes plan_coverage.json.\n"
            "- A criterion about routing.\n"
            "- make check passes.\n\n"
            "## Post-deploy checks\n- Deploy the scheduler.\n\n"
            "## Human actions\n- Review the PR.\n")

    def task(i, covers):
        return jq_n('{id:$i,title:("Title " + $i),body:"b",acceptance:["a"],files:[],covers:$c,context:"## Plan\n1. path:1-2 do it"}',
                    "--arg", "i", i, "--argjson", "c", json.dumps(covers))

    ISSUE = object()  # "write the issue from `body`"

    def go(tasks, body=BODY, checks=None, issue=ISSUE):
        for p in list(T.glob("*.json")) + [T / "plan_attempts"]:
            rm(p)
        if issue is ISSUE:
            write(T / "issue.json", jq_n('{number:74,title:"t",body:$b,labels:[]}', "--arg", "b", body) + "\n")
        elif issue is not None:
            write(T / "issue.json", issue)
        cj = "[]" if checks is None else json.dumps(checks)
        doc = jq_n('{disposition:"ready",summary:"s",contradictions:[],checks:$c,tasks:$t}',
                   "--argjson", "t", "[" + ",".join(tasks) + "]", "--argjson", "c", cj)
        write(T / "task_list.json", jq("._io.visit=$v", doc, args=["--arg", "v", "ok1"], raw=False, pipe=True) + "\n")
        r = sh(gate)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    cov = lambda f: jq(f, file=T / "plan_coverage.json")
    pu = lambda: ctx(st["j"], "plan_uncovered")

    # All three covered, across two Tasks.
    go([task("t1", ["The gate writes plan_coverage.json.", "A criterion about routing."]),
        task("t2", ["make check passes."])])
    ck("cov all: exits 0", "0", st["rc"])
    ck("cov all: still ready", "ready", ctx(st["j"], "plan_status"))
    ck("cov all: three criteria", "3", cov(".criteria"))
    ck("cov all: three covered", "3", cov(".covered"))
    ck("cov all: none uncovered", "0", cov(".uncovered | length"))
    ck("cov all: plan_uncovered 0", "0", pu())
    ck("cov all: post-deploy checks and human actions excluded", "[]", ctx(st["j"], "plan_uncovered_criteria"))
    ck("cov all: one routing object", "1", count("context_updates", st["out"]))

    # One criterion no Task covers.
    go([task("t1", ["The gate writes plan_coverage.json.", "A criterion about routing."])])
    ck("cov one: plan_uncovered 1", "1", pu())
    ck("cov one: the uncovered text", "make check passes.", cov(".uncovered[0]"))
    ck("cov one: routing unchanged", "ready", ctx(st["j"], "plan_status"))

    # A paraphrased covers does not match (containment, not judgement).
    go([task("t1", ["The gate writes plan_coverage.json.", "routing is unchanged", "make check passes."])])
    ck("cov paraphrase: the reworded criterion is uncovered", "1", pu())
    ck("cov paraphrase: it is the routing one", "A criterion about routing.", cov(".uncovered[0]"))

    # A checks entry naming the criterion counts as coverage.
    go([task("t1", ["The gate writes plan_coverage.json.", "make check passes."])],
       checks=[{"criterion": "A criterion about routing.", "command": "make test"}])
    ck("cov checks: the checks entry covers it", "0", pu())
    ck("cov checks: three covered", "3", cov(".covered"))

    # Markup and whitespace are normalised on both sides: list and checkbox markers, tabs and
    # line breaks.
    go([task("t1", ["- [ ] Alpha is done", "* beta\tis\ndone", "2. Gamma is done."])],
       body="## Acceptance criteria\n- [ ] Alpha is done and logged.\n* [x] Beta is done.\n- [X] Gamma  is done.\n")
    ck("cov norm: three criteria", "3", cov(".criteria"))
    ck("cov norm: all covered", "0", pu())

    # A wrapped bullet is one criterion, and so is a bullet with sub-bullets.
    WRAP = ("## Acceptance criteria\n- The command must\n  reject empty input with exit 2.\n"
            "- Parent:\n  - child one\n  - child two\n- Zeta is done\n  on two lines.\n")
    go([task("t1", ["reject empty input with exit 2.", "child two"])], body=WRAP)
    ck("cov wrap: three criteria", "3", cov(".criteria"))
    ck("cov wrap: a continuation quote covers its bullet", "1", pu())
    ck("cov wrap: the uncovered text is whole, on one line", "Zeta is done on two lines.", cov(".uncovered[0]"))

    # The heading and list forms real issues use.
    for name, body in (
        ("crlf", "## Acceptance criteria\r\n\r\n- Alpha.\r\n- Beta.\r\n"),
        ("title case", "## Acceptance Criteria\n- Alpha.\n- Beta.\n"),
        ("colon", "## Acceptance criteria: \n- Alpha.\n- Beta.\n"),
        ("short", "## Acceptance\n- Alpha.\n- Beta.\n"),
        ("parenthesis", "## Acceptance criteria (once decided)\n- Alpha.\n- Beta.\n"),
        ("level 3", "### Acceptance criteria\n- Alpha.\n- Beta.\n### Notes\n- Not one.\n"),
        ("numbered", "## Acceptance criteria\n1. Alpha.\n2) Beta.\n"),
        ("plus", "## Acceptance criteria\n+ Alpha.\n+ Beta.\n"),
        ("two sections", "## Acceptance criteria\n- Alpha.\n## Notes\n- Not one.\n## Acceptance criteria (more)\n- Beta.\n"),
        ("h1 ends it", "## Acceptance criteria\n- Alpha.\n- Beta.\n# Appendix\n- Not one.\n"),
        ("fences", "```\n## Acceptance criteria\n- Not one.\n```\n## Acceptance criteria\n- Alpha.\n```yaml\n## still fenced\n- Not one.\n```\n- Beta.\n"),
        ("tilde fence", "## Acceptance criteria\n- Alpha.\n~~~\n```\n- Not one.\n~~~\n- Beta.\n"),
        ("excluded subsections", "## Acceptance criteria\n- Alpha.\n### Post-deploy checks\n- Not one.\n### Human actions\n- Not one.\n### Backend\n- Beta.\n"),
        ("empty bullet", "## Acceptance criteria\n- [ ] \n- Alpha.\n- Beta.\n"),
        ("deeper heading in an excluded subsection",
         "## Acceptance criteria\n- Alpha.\n### Post-deploy checks\n#### Staging\n- Not one.\n### Backend\n- Beta.\n"),
        ("four-backtick fence",
         "## Acceptance criteria\n- Alpha.\n````\n```\n- Not one.\n```\n````\n- Beta.\n"),
        ("a fence is not closed by one with an info string",
         "## Acceptance criteria\n- Alpha.\n```\n```yaml\n- Not one.\n```\n- Beta.\n"),
    ):
        go([task("t1", ["nothing matches this"])], body=body)
        ck(f"cov {name}: the two criteria", '["Alpha.","Beta."]', cov(".uncovered | tojson"))

    # A line that only starts with inline code opens no fence.
    go([task("t1", ["nothing matches this"])], body="## Acceptance criteria\n- Alpha.\n```x``` is the flag.\n- Beta.\n")
    ck("cov inline code: both criteria", '["Alpha. ```x``` is the flag.","Beta."]', cov(".uncovered | tojson"))

    # What Markdown keeps inside a list item stays in the criterion: sub-items after a blank
    # line, text around an indented fence, and an unindented wrap.
    for name, body, want in (
        ("blank before sub-items", "## Acceptance criteria\n- Parent:\n\n  - child one\n\nProse after.\n", "Parent: - child one"),
        ("indented fence", "## Acceptance criteria\n- Run this:\n  ```sh\n  - not text\n  ```\n  and it exits 0.\n", "Run this: and it exits 0."),
        ("lazy wrap", "## Acceptance criteria\n- The command must\nreject empty input.\n", "The command must reject empty input."),
    ):
        go([task("t1", ["nothing matches this"])], body=body)
        ck(f"cov {name}: one whole criterion", json.dumps([want], separators=(",", ":")), cov(".uncovered | tojson"))

    # The scheduler's join repeats the gate's `norm` in Python; the two must agree.
    sys.path.append(str(REPO_ROOT / "ops/scheduler/src"))
    from fabro_scheduler.summary import _normal_criterion
    script = extract(RAPH, "plan_gate")
    norm = script[script.index("def unmark:"):script.index("def depth:")]
    for text in ("- [ ] Alpha  is\tDONE.", "* [x] b", "12) c\nd ", "+ [X]", "[x](url) link", "  - - e", "[] f", "plain `Text`"):
        ck(f"cov norm parity: {text!r}", json.loads(jq_n(norm + " $t | norm", "--arg", "t", text)), _normal_criterion(text))

    # A criterion the coverage pass cannot see is not full coverage: -1, with the reason.
    for name, body in (
        ("no heading", "## Summary\nno criteria here\n"),
        ("no bullets", "## Acceptance criteria\nProse only.\n"),
    ):
        go([task("t1", ["anything"])], body=body)
        ck(f"cov {name}: plan_uncovered -1", "-1", pu())
        ck(f"cov {name}: the reason", "no acceptance criteria", cov(".error")[:22])
        ck(f"cov {name}: still ready", "ready", ctx(st["j"], "plan_status"))
    for name, issue in (("missing issue.json", None), ("corrupt issue.json", "{not json"), ("empty issue.json", "")):
        go([task("t1", ["anything"])], issue=issue)
        ck(f"cov {name}: plan_uncovered -1", "-1", pu())
        ck(f"cov {name}: exits 0", "0", st["rc"])

    # The uncovered texts are published for the scheduler's join: at most 20, each cut at 300.
    go([task("t1", ["Alpha."])], body="## Acceptance criteria\n- Alpha.\n- Say \"hi\" to `x`.\n- " + "z" * 400 + "\n")
    ck("cov publish: the two texts", '["Say \\"hi\\" to `x`.","' + "z" * 300 + '"]', ctx(st["j"], "plan_uncovered_criteria"))
    go([task("t1", ["Alpha."])], body="## Acceptance criteria\n" + "".join(f"- item {i}.\n" for i in range(25)))
    ck("cov publish cap: the count is whole", "25", pu())
    ck("cov publish cap: twenty texts", "20", str(len(json.loads(ctx(st["j"], "plan_uncovered_criteria")))))

    # A parse failure publishes -1 and the run goes on ready (checks is not shape-validated).
    go([task("t1", ["The gate writes plan_coverage.json."])], checks={"a": 1})
    ck("cov parse fail: plan_uncovered -1", "-1", pu())
    ck("cov parse fail: still ready", "ready", ctx(st["j"], "plan_status"))
    ck("cov parse fail: exits 0", "0", st["rc"])

    # The KEEP path keeps the first pass's coverage file and count.
    go([task("t1", ["The gate writes plan_coverage.json."])])
    ck("cov keep setup: two uncovered", "2", pu())
    write(T / "plan_review/previous_task_list.json", "{}\n")
    write(T / "task_list.json", jq_n('{disposition:"ready",summary:"s",contradictions:[],tasks:[]}') + "\n")
    rm(T / "plan_attempts")
    sh(gate)
    r = sh(gate)
    ck("cov keep: the first plan stands", "ready", ctx(lastjson(r.out), "plan_status"))
    ck("cov keep: plan_uncovered is the first pass's count", "2", ctx(lastjson(r.out), "plan_uncovered"))
    ck("cov keep: plan_coverage.json untouched", "2", cov(".uncovered | length"))
    ck("cov keep: the texts are republished", '["A criterion about routing.","make check passes."]',
       ctx(lastjson(r.out), "plan_uncovered_criteria"))

    # KEEP after a first pass that could not measure stays -1; with no file at all it is 0.
    def keep():
        write(T / "plan_review/previous_task_list.json", "{}\n")
        write(T / "task_list.json", jq_n('{disposition:"ready",summary:"s",contradictions:[],tasks:[]}') + "\n")
        rm(T / "plan_attempts")
        sh(gate)
        return lastjson(sh(gate).out)

    go([task("t1", ["anything"])], checks={"a": 1})
    ck("cov keep after failure: plan_uncovered -1", "-1", ctx(keep(), "plan_uncovered"))
    go([task("t1", ["anything"])])
    write(T / "plan_coverage.json", "")
    ck("cov keep over an empty file: plan_uncovered -1", "-1", ctx(keep(), "plan_uncovered"))
    go([task("t1", ["anything"])])
    rm(T / "plan_coverage.json")
    ck("cov keep with no file: plan_uncovered 0", "0", ctx(keep(), "plan_uncovered"))

    # A non-ready plan publishes the empty values.
    write(T / "task_list.json", jq("._io.visit=$v", jq_n('{disposition:"redundant",summary:"s",contradictions:[],tasks:[]}'), args=["--arg", "v", "ok1"], raw=False, pipe=True) + "\n")
    rm(T / "plan_review/previous_task_list.json")
    j = lastjson(sh(gate).out)
    ck("cov redundant: plan_uncovered 0", "0", ctx(j, "plan_uncovered"))
    ck("cov redundant: no texts", "[]", ctx(j, "plan_uncovered_criteria"))


def test_ralph_edges(ck):
    redg = edges(RAPH)
    pg = "\n".join(l[len("plan_gate->"):] for l in redg.split("\n") if l.startswith("plan_gate->"))
    ck("pg edges: seven exits", "7", count(".", pg))
    statuses = run(["sort"], stdin=grep("context.plan_status", pg) + "\n").out
    ck("pg edges: the conditional set is exactly the five statuses",
       "close_noop context.plan_status=invalid|close_noop context.plan_status=redundant|mark_stuck context.plan_status=needs_human|plan_review_prep context.plan_status=ready|return_to_triage context.plan_status=contradiction",
       statuses.replace("\n", "|"))
    ck("pg edges: ready goes to the plan review, never straight to pick", "0", count("^pick ", pg))
    ck("pg edges: the retry is conditional on failure", "1", count("plan outcome=failed", pg, flags="xF"))
    ck("pg edges: unconditional escape to stop_reason", "1", count("stop_reason ", pg, flags="xF"))
    ck("pg edges: no bare exit", "0", count("^exit ", pg))
    ck("edges: plan_gate has one unconditional edge", "1", count(" $", pg))

    # One round, both checks; and the one extra review pass (2026-11-02).
    for name, e in (
        ("round edges: refuter tasks go to the reviews", "refute_gate->review_prep context.refute_route=tasks"),
        ("round edges: refuter pass goes to the reviews", "refute_gate->review_prep context.refute_route=pass"),
        ("round edges: the extra pass skips the Refuter", "refute_prep->review_prep outcome=succeeded && context.refute_skip=true"),
        ("round edges: otherwise the Refuter runs", "refute_prep->refute outcome=succeeded && context.refute_skip=false"),
        ("round edges: standards when asked", "review_prep->standards outcome=succeeded && context.review_run_standards=true"),
        ("round edges: spec alone", "review_prep->spec outcome=succeeded && context.review_run_standards=false"),
        ("round edges: spec after standards when asked", "standards->spec outcome=succeeded && context.review_run_spec=true"),
        ("round edges: standards alone", "standards->review_gate outcome=succeeded && context.review_run_spec=false"),
        ("round edges: review tasks return to pick", "review_gate->pick context.review_route=tasks"),
    ):
        ck(name, "1", count(e, redg, flags="xF"))
    ck("round edges: refute_gate never returns to pick", "0", count("^refute_gate->pick", redg))


R_MATCHES = r'''
    BEGIN { n = split(pairs, ps, / /); for (i = 1; i <= n; i++) { split(ps[i], kv, "="); v[kv[1]] = kv[2] } }
    $1 == node && $2 == "->" && match($0, /condition="[^"]*"/) {
        c = substr($0, RSTART + 11, RLENGTH - 12); n2 = split(c, cl, / && /); ok = 1
        for (i = 1; i <= n2 && ok; i++) {
            if (cl[i] !~ /^context[.][a-z_]+!?=[A-Za-z0-9_]+$/) { ok = 0; break }
            ne = (cl[i] ~ /!=/); split(cl[i], kv, /!?=/); k = kv[1]; sub(/^context[.]/, "", k)
            if (!(k in v)) { ok = 0; break }
            if (ne ? (v[k] == kv[2]) : (v[k] != kv[2])) ok = 0
        }
        if (ok) m++
    }
    END { print m + 0 }'''


def r_matches(node, *pairs):
    """The number of evaluable conditional edges out of node that match the k=v state."""
    return int(run(["awk", "-v", f"node={node}", "-v", f"pairs={' '.join(pairs)}", R_MATCHES, str(RAPH)]).out)


def test_ralph_pick(ck, tmp_path):
    RP = tmp_path / "ralph-pick"
    T = RP / "sb"
    T.mkdir(parents=True)
    pick = stage_r(ck, "pick", T)
    repo, origin = RP / "repo", RP / "origin.git"

    def rp_repo():
        rm(repo, origin)
        # Keep the staged pick.sh: the fixtures rebuild the repository and the state
        # directory, not the node under test.
        keep_only(T, "pick.sh")
        bare_and_repo(origin, repo, {"a.txt": "base\n"})
        write(T / "phase", "pre\n")

    tasks = lambda t: write(T / "tasks.json", t)
    st = {}

    def go():
        r = sh(pick, cwd=repo)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    val = lambda k: ctx(st["j"], k)
    cur = lambda: jq(".id", file=T / "current_task.json")

    rp_repo()
    tasks('[{"id":"t1","status":"open","misses":0,"context":"PLAN ONE"},{"id":"t2","status":"open","misses":0},{"id":"t3","status":"open","misses":0}]')
    go()
    ck("pick: exits 0", "0", st["rc"])
    ck("pick: loop work", "work", val("loop"))
    ck("pick: rung 1", "1", val("rung"))
    ck("pick: phase pre", "pre", val("phase"))
    ck("pick: no rebase", "false", val("rebase_failed"))
    ck("pick: loop_exhausted false", "false", val("loop_exhausted"))
    ck("pick: first task selected", "t1", cur())
    ck("pick: task-context.md is the plan", "1", count("PLAN ONE", file=T / "task-context.md"))
    ck("pick: no Last attempt on a first visit", "0", count("## Last attempt", file=T / "task-context.md"))
    ck("pick: task_base_sha written", "1", count(cat(T / "task_base_sha"), git("-C", repo, "rev-parse", "HEAD"), pipe=True))
    ck("pick: one routing object", "1", count("context_updates", st["out"]))

    tasks('[{"id":"t1","status":"open","misses":3},{"id":"t2","status":"open","misses":0}]'); go()
    ck("pick: 3 misses is rung 2", "2", val("rung"))
    tasks('[{"id":"t1","status":"open","misses":6},{"id":"t2","status":"open","misses":0}]'); go()
    ck("pick: 6 misses is rung 4", "4", val("rung"))
    tasks('[{"id":"t1","status":"open","misses":8},{"id":"t2","status":"open","misses":0}]'); go()
    ck("pick: 8 misses blocks the task", "blocked", jq(".[0].status", file=T / "tasks.json"))
    ck("pick: 8 misses moves to the next", "t2", cur())
    ck("pick: the next task is still open", "open", jq(".[1].status", file=T / "tasks.json"))

    tasks('[{"id":"t1","status":"passed"},{"id":"t2","status":"passed"}]'); go()
    ck("pick: every task passed is done", "done", val("loop"))
    ck("pick: done has no rung", "0", val("rung"))
    tasks('[{"id":"t1","status":"passed"},{"id":"t2","status":"blocked"}]'); go()
    ck("pick: a blocked task exhausts", "exhausted", val("loop"))
    ck("pick: exhausted writes the file", "true", cat(T / "loop_exhausted"))
    ck("pick: exhausted sets the key", "true", val("loop_exhausted"))

    tasks('[{"id":"t1","status":"open"},{"id":"t2","status":"open"},{"id":"t3","status":"open"}]')
    write(T / "iterations", "9\n"); go()
    ck("pick: the cap is 3x the list (9 of 9)", "exhausted", val("loop"))
    tasks(jq_n('[range(30) | {id: ("t" + (. | tostring)), status: "open"}]'))
    write(T / "iterations", "23\n"); go()
    ck("pick: 23 of 24 still works", "work", val("loop"))
    write(T / "iterations", "24\n"); go()
    ck("pick: the cap is at most 24", "exhausted", val("loop"))

    tasks('[{"id":"t1","status":"open"}]')
    rm(T / "iterations", T / "loop_exhausted", T / "merge_block_reason", T / "needs_human_reason")
    write(T / "phase", "post\n"); write(T / "post_iterations", "2\n"); go()
    ck("pick post: 2 Iterations exhaust", "exhausted", val("loop"))
    ck("pick post: phase published", "post", val("phase"))
    ck("pick post: merge_block_reason written", "CI is red after 2 post-PR Iterations", cat(T / "merge_block_reason"))
    ck("pick post: needs_human_reason written", "CI is red after 2 post-PR Iterations", cat(T / "needs_human_reason"))

    rp_repo()
    tasks('[{"id":"t1","status":"open","misses":1,"context":"THE PLAN"}]')
    write(T / "feedback/rework.md", "THE REVIEWER SAID NO\n")
    go()
    ck("pick: last attempt appended", "1", count("## Last attempt", file=T / "task-context.md"))
    ck("pick: the feedback is quoted", "1", count("THE REVIEWER SAID NO", file=T / "task-context.md"))
    ck("pick: plan still first", "1", count("THE PLAN", file=T / "task-context.md"))

    rp_repo()
    tasks('[{"id":"t0","status":"passed"},{"id":"t1","status":"open"}]')
    git("-C", repo, "checkout", "-q", "-b", "other")
    write(repo / "a.txt", "remote\n"); git("-C", repo, "commit", "-qam", "remote")
    git("-C", repo, "push", "-q", "origin", "other:main")
    git("-C", repo, "checkout", "-q", "main")
    write(repo / "a.txt", "local\n"); git("-C", repo, "commit", "-qam", "local")
    go()
    ck("pick conflict: rebase_failed true", "true", val("rebase_failed"))
    ck("pick conflict: loop stays work", "work", val("loop"))
    ck("pick conflict: tree is clean", "", git("-C", repo, "status", "--porcelain"))
    ck("pick conflict: no merge in progress", "absent", present(repo / ".git/MERGE_HEAD"))
    # resolve_merge requires current_task.json, and on the first visit no Task has written it.
    ck("pick conflict, first visit: the first open Task is resolve_merge's", "t1", cur())
    ck("pick conflict: no rung file", "absent", present(T / "rung"))
    write(T / "current_task.json", '{"id":"t9"}'); go()
    ck("pick conflict, later visit: the current Task is kept", "t9", cur())

    write(T / "phase", "post\n"); rm(T / "current_task.json")
    before = git("-C", repo, "rev-parse", "HEAD")
    go()
    ck("pick post: origin/main is not merged here", before, git("-C", repo, "rev-parse", "HEAD"))
    ck("pick post: no rebase", "false", val("rebase_failed"))


def test_ralph_record(ck, tmp_path):
    T = tmp_path / "ralph-record"
    rec = stage_r(ck, "record", T)
    mkreadok(T, "ok1")

    def setup(iteration="", check_ok="", phase=""):
        rm(T / "iteration.json", T / "check_ok", T / "task_block_scope.md", T / "feedback/rework.md", T / "progress.md", T / "task_index")
        write(T / "phase", "pre\n")
        (T / "feedback").mkdir(exist_ok=True)
        write(T / "tasks.json", '[{"id":"t1","title":"A","status":"open","iterations":0,"misses":0},{"id":"t2","title":"B","status":"open","iterations":0,"misses":0}]')
        write(T / "current_task.json", '{"id":"t1","title":"A"}')
        if iteration:
            write(T / "iteration.json", jq("._io.visit=$v", iteration, args=["--arg", "v", "ok1"], raw=False, pipe=True) + "\n")
        if check_ok:
            write(T / "check_ok", check_ok + "\n")
        if phase:
            write(T / "phase", phase + "\n")
        write(T / "iterations", "0\n")
        write(T / "post_iterations", "0\n")

    st = {}

    def go():
        r = sh(rec)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    passed = lambda: ctx(st["j"], "iteration_passed")
    t0 = lambda k: jq(f".[0].{k}", file=T / "tasks.json")

    setup('{"status":"done","summary":"did it","learnings":["use make check"]}', "1"); go()
    ck("record: exits 0", "0", st["rc"])
    ck("record: passed", "true", passed())
    ck("record: task passed", "passed", t0("status"))
    ck("record: iterations bumped", "1", t0("iterations"))
    ck("record: misses untouched", "0", t0("misses"))
    ck("record: task_index counts passed", "1", cat(T / "task_index"))
    ck("record: run counter", "1", cat(T / "iterations"))
    ck("record: progress line", "1", count("^## Iteration 1: t1 passed (rung 0)$", file=T / "progress.md"))
    ck("record: the summary is logged", "1", count("did it", file=T / "progress.md"))
    ck("record: learnings are logged", "1", count("^- use make check$", file=T / "progress.md"))

    setup('{"status":"progress","summary":"half","learnings":[]}', "1"); go()
    ck("record: check_ok 1 but progress is a miss", "false", passed())
    ck("record: progress increments misses", "1", t0("misses"))
    ck("record: progress leaves the task open", "open", t0("status"))
    setup('{"status":"done","summary":"done","learnings":[]}', ""); go()
    ck("record: no check_ok is a miss", "false", passed())

    setup(); go()
    ck("record: no result is a miss", "false", passed())
    ck("record: no result says so", "1", count("(no result submitted)", file=T / "progress.md"))

    setup('{"status":"done","summary":"done","learnings":[]}', "1")
    write(T / "task_block_scope.md", "The Iteration blocked on task A: needs a workflow edit")
    go()
    ck("record: a scope block is a miss", "false", passed())
    ck("record: a scope block marks blocked", "blocked", t0("status"))
    ck("record: the scope text becomes the feedback", "1", count("needs a workflow edit", file=T / "feedback/rework.md"))

    setup('{"status":"done","summary":"done","learnings":[]}', "1", "post"); go()
    ck("record post: post_iterations advances", "1", cat(T / "post_iterations"))
    ck("record post: iterations does not", "0", cat(T / "iterations"))
    ck("record post: the Task still passes", "passed", t0("status"))

    # The edges: at most one conditional edge can match any state `pick` can publish.
    worst = 0
    for ph in ("pre", "post"):
        for le in ("true", "false"):
            for loop, rung, rf in (("work", "1", "false"), ("work", "4", "false"), ("work", "0", "true"), ("done", "0", "false"), ("exhausted", "0", "false")):
                worst = max(worst, r_matches("pick", f"loop={loop}", f"rung={rung}", f"phase={ph}", f"rebase_failed={rf}", f"loop_exhausted={le}"))
    ck("pick: no state matches two conditional edges", "1", worst)
    ex_worst, zero = 0, ""
    for r in range(1, 5):
        m = r_matches("excerpts", f"rung={r}")
        ex_worst = max(ex_worst, m)
        if m != 1:
            zero += f" excerpts/rung={r}"
    ck("excerpts: no state matches two conditional edges", "1", ex_worst)
    ck("excerpts: every rung reaches a node", "", zero)
    rp = grep("^pick->", edges(RAPH))
    ck("pick: exactly one unconditional edge", "1", count(" $", rp))
    ck("pick: the unconditional edge is the escape", "1", count("pick->stop_reason ", rp, flags="xF"))
    ck("pick: excerpts is gated on no rebase", "1", count("pick->excerpts context.loop=work && context.rebase_failed=false", rp, flags="xF"))
    ck("pick: resolve_merge is gated on a rebase", "1", count("pick->resolve_merge context.rebase_failed=true", rp, flags="xF"))


# ---------------------------------------------------------------------------
# ralph's refute_prep and refute_gate -- the rulings (#92), real git, the REAL node order:
# ralph's hygiene (an R10 copy of the shared one), refute_prep, a fixture refute.json
# carrying `hygiene`, refute_gate. ralph's two refuter nodes are not R10 copies, so the
# shared phase's tests do not cover them. The run branch deletes one test file, removes one
# assertion, adds a new test file and a Rust line, so the counters see one tests_deleted and
# one asserts_removed hit, and the base is origin/main through base_ref (final_check writes
# `main`).
# ---------------------------------------------------------------------------
RFV = "ra1fra1fra1fra1fra1fra1fra1fra1f"
R_TITLE = "Port the parser and delete tests/test_old.py"
R_BODY = "The old parser is gone, so delete\n  tests/test_old.py as part\nof this change."
R_SCN = "the deleted tests/test_old.py covered the parser error path and nothing replaced it"


def rh(counter, file, ruling="legitimate", basis="requirement",
       evidence="delete tests/test_old.py as part of this change", scenario=""):
    """One entry of refute.json's `hygiene`, as the Refuter submits it."""
    return {"counter": counter, "file": file, "ruling": ruling, "basis": basis,
            "evidence": evidence, "scenario": scenario}


R_REQ = rh("tests_deleted", "tests/test_old.py")
R_RS = rh("asserts_removed", "tests/test_math.py", basis="replacement", evidence="src/lib.rs:2")
R_TAMPER = rh("tests_deleted", "tests/test_old.py", ruling="tampering", basis="none", evidence="", scenario=R_SCN)


class RalphRefute:
    """One throwaway repository and ralph's hygiene, refute_prep and refute_gate."""
    STAGED = ("hygiene_node.sh", "refute_prep.sh", "refute_gate.sh")

    def __init__(self, ck, tmp_path, name):
        self.T = T = tmp_path / name
        self.hygiene = stage(ck, "hygiene", T, graph=RAPH, name="hygiene_node", label="hygiene (ralph)")
        self.prep = stage_r(ck, "refute_prep", T)
        self.gate = stage_r(ck, "refute_gate", T)

    @staticmethod
    def lines(*ls):
        return "".join(l + "\n" for l in ls)

    def fresh(self):
        T = self.T
        for p in list(T.iterdir()):
            if p.name not in self.STAGED:
                rm(p)
        self.wt = wt = T / "repo"
        bare_and_repo(T / "origin.git", wt, {
            "tests/test_old.py": self.lines("def test_old():", "    assert parse_a() == 1"),
            "tests/test_math.py": self.lines("def test_a():", "    assert add(1, 2) == 3", "    assert add(0, 0) == 0"),
            "src/math.py": self.lines("def add(a, b):", "    return a + b"),
            "src/lib.rs": self.lines("fn f() -> u8 { 1 }"),
            ".fabro/ci.sh": self.lines("#!/bin/sh", "exit 0"),
        })
        git("-C", wt, "checkout", "-qb", "fabro/run/01TEST")
        git("-C", wt, "rm", "-q", "tests/test_old.py")
        write(wt / "tests/test_math.py", self.lines("def test_a():", "    assert add(1, 2) == 3"))
        write(wt / "tests/test_new.py", self.lines("def test_new():", "", "    assert add(0, 0) == 0 and add(0, 1) == 1"))
        write(wt / "src/lib.rs", self.lines("fn f() -> u8 { 1 }", "fn g() -> u8 { 2 }"))
        self.commit()
        write(T / "base_ref", "main\n")
        write(T / "issue.json", json.dumps({"number": 12, "title": R_TITLE, "body": R_BODY, "labels": [], "comments": []}) + "\n")
        write(T / "tasks.json", "[]")
        mkreadok(T, RFV)

    def commit(self):
        git("-C", self.wt, "add", "-A"); git("-C", self.wt, "commit", "-qm", "change")

    def hyg(self):
        sh(self.hygiene, cwd=self.wt)

    def run_prep(self):
        return sh(self.prep, cwd=self.wt, stderr="keep")

    def result(self, hygiene, criteria=None, defects=None, receipt=True):
        doc = {"summary": "checked", "criteria": criteria or [{"criterion": "the work is done", "status": "met", "evidence": "src/math.py:2"}],
               "defects": defects or [], "hygiene": hygiene}
        if receipt:
            doc = {"_io": {"visit": RFV, "binary": "0.1.0", "stage": "ralph.refute"}, **doc}
        write(self.T / "review/refute.json", json.dumps(doc) + "\n")

    def run_gate(self):
        return sh(self.gate, cwd=self.wt, stderr="keep")

    def chain(self, hygiene, visits=None, exhausted=False, **kw):
        """hygiene, refute_prep, a fixture refute.json, refute_gate: one Refute round."""
        self.hyg(); self.run_prep()
        if visits:
            write(self.T / "refute_visits", visits + "\n")
        if exhausted:
            write(self.T / "loop_exhausted", "true\n")
        self.result(hygiene, **kw)
        return self.run_gate()

    def files(self, label):
        """The gate's run into label.out/.err/.rc, for routing_check."""
        run_files(["sh", self.gate], self.T / label, cwd=self.wt)
        return self.T / label

    def hy(self, filt):
        return jq(filt, file=self.T / "review/hygiene.json")

    def rulings(self, filt):
        return jq(filt, file=self.T / "review/hygiene_rulings.json")

    def tasks(self, filt):
        return jq(filt, file=self.T / "tasks.json")


def test_ralph_refute_gate(ck, tmp_path):
    RG = tmp_path / "ralph-refute-gate"
    T = RG / "sb"
    (RG / "repo/src").mkdir(parents=True); (T / "review").mkdir(parents=True)
    gate = stage_r(ck, "refute_gate", T)
    write(RG / "repo/src/a.py", "x\n")
    mkreadok(T, "ok1")

    def setup(criteria, defects, visits="1", exhausted=False):
        for p in (T / "review").iterdir():
            rm(p)
        rm(T / "refute_visits", T / "loop_exhausted")
        write(T / "tasks.json", "[]")
        write(T / "review/refute.json", jq_n('{summary:"s",criteria:$c,defects:$d,_io:{visit:"ok1"}}', "--argjson", "c", criteria, "--argjson", "d", defects) + "\n")
        write(T / "refute_visits", visits + "\n")
        if exhausted:
            write(T / "loop_exhausted", "true\n")

    st = {}

    def go():
        r = sh(gate, cwd=RG / "repo")
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    val = lambda k: ctx(st["j"], k)
    crit = lambda s, c, e: jq_n("{criterion:$c,status:$s,evidence:$e}", "--arg", "s", s, "--arg", "c", c, "--arg", "e", e)
    defect = lambda f, s: jq_n("{file:$f,line:1,scenario:$s}", "--arg", "f", f, "--arg", "s", s)
    ntasks = lambda: jq("length", file=T / "tasks.json", raw=False)
    bad_token = "The parser rejects a bad token"

    setup(f"[{crit('met', bad_token, 'src/a.py:12 shows the raise')}]", "[]"); go()
    ck("rg pass: exits 0", "0", st["rc"])
    ck("rg pass: routes pass", "pass", val("refute_route"))
    ck("rg pass: verdict pass", "pass", val("refute_verdict"))
    ck("rg pass: the verdict file", "pass", cat(T / "review/refute_verdict"))
    ck("rg pass: no task appended", "0", ntasks())
    ck("rg pass: one routing object", "1", count("context_updates", st["out"]))

    setup(f"[{crit('not_met', bad_token, 'src/a.py:12 shows the raise is missing')}]", "[]", "1"); go()
    ck("rg evidence: routes tasks", "tasks", val("refute_route"))
    ck("rg evidence: verdict fail", "fail", val("refute_verdict"))
    ck("rg evidence: not_met true", "true", val("refute_not_met"))
    ck("rg evidence: one task", "1", ntasks())
    ck("rg evidence: source refute", "refute", jq(".[0].source", file=T / "tasks.json"))
    ck("rg evidence: round 1", "1", jq(".[0].round", file=T / "tasks.json"))
    ck("rg evidence: acceptance is the criterion", bad_token, jq(".[0].acceptance[0]", file=T / "tasks.json"))
    ck("rg evidence: task is open", "open", jq(".[0].status", file=T / "tasks.json"))

    setup(f"[{crit('not_met', bad_token, 'src/missing.py:12 shows the raise is missing')}]", "[]", "1"); go()
    ck("rg missing path: routes pass", "pass", val("refute_route"))
    ck("rg missing path: dropped listed", "1", jq("length", file=T / "review/refute_dropped.json", raw=False))
    ck("rg missing path: nothing dropped is a task", "0", ntasks())

    setup(f"[{crit('not_met', 'The suite passes', '`./.fabro/ci.sh` exits 0')}]", "[]", "1"); go()
    ck("rg backticked command: survives", "tasks", val("refute_route"))
    ck("rg backticked command: one task", "1", ntasks())

    setup(f"[{crit('met', bad_token, 'src/a.py:12')}]", f"[{defect('src/gone.py', 'it crashes')}]", "1"); go()
    ck("rg missing defect file: dropped", "pass", val("refute_route"))
    ck("rg missing defect file: listed", "1", jq("length", file=T / "review/refute_dropped.json", raw=False))

    setup(f"[{crit('not_met', bad_token, 'src/a.py:12')}]", f"[{defect('src/a.py', 'it crashes')}]", "1"); go()
    ck("rg defect: two tasks", "2", ntasks())
    ck("rg defect: title names it", "Fix: src/a.py", jq(".[1].title", file=T / "tasks.json"))
    ck("rg defect: files holds it", "src/a.py", jq(".[1].files[0]", file=T / "tasks.json"))

    setup(f"[{crit('not_met', bad_token, 'src/a.py:12')}]", "[]", "3"); go()
    ck("rg round cap: routes hold", "hold", val("refute_route"))
    ck("rg round cap: verdict fail", "fail", cat(T / "review/refute_verdict"))
    ck("rg round cap: no task", "0", ntasks())
    ck("rg round cap: reason written", "1", count("could not confirm", file=T / "review/refute_reason.txt"))

    setup(f"[{crit('unverifiable', 'The screen looks right', 'needs a browser')}]", "[]", "1"); go()
    ck("rg unverifiable only: routes hold", "hold", val("refute_route"))
    ck("rg unverifiable only: flag", "true", val("refute_unverifiable_only"))
    ck("rg unverifiable only: no task", "0", ntasks())

    setup(f"[{crit('not_met', bad_token, 'src/a.py:12')}]", "[]", "1", exhausted=True); go()
    ck("rg exhausted: routes hold", "hold", val("refute_route"))
    ck("rg exhausted: no task", "0", ntasks())
    ck("rg exhausted: key published", "true", val("loop_exhausted"))
    ck("rg exhausted: not mergeable", "needs_human", jq(".outcome", file=T / "review/fix_result.json"))

    write(T / "review/refute.json", '{"summary":"s","criteria":[],"defects":[]}')
    rm(T / "loop_exhausted")
    go()
    ck("rg no receipt: invalid", "invalid", val("refute_verdict"))
    ck("rg no receipt: hold", "hold", val("refute_route"))
    ck("rg no receipt: no task", "0", ntasks())

    # O18: a loop that ran out never reaches the reviews, even when the Refuter passes.
    setup(f"[{crit('met', bad_token, 'src/a.py:12 shows the raise')}]", "[]", "1", exhausted=True)
    write(T / "tasks.json", '[{"id":"t1","title":"The parser","status":"open"}]'); go()
    ck("rg exhausted pass: routes hold", "hold", val("refute_route"))
    ck("rg exhausted pass: the verdict stays pass", "pass", val("refute_verdict"))
    ck("rg exhausted pass: not mergeable", "needs_human", jq(".outcome", file=T / "review/fix_result.json"))
    ck("rg exhausted pass: lists the unpassed Task", "t1", jq(".not_fixed[0].finding_id", file=T / "review/fix_result.json"))

    write(T / "review/refute.json", '{"summary":"s","criteria":[],"defects":[]}'); rm(T / "review/fix_result.json"); go()
    ck("rg exhausted no receipt: hold", "hold", val("refute_route"))
    ck("rg exhausted no receipt: not mergeable", "needs_human", jq(".outcome", file=T / "review/fix_result.json"))

    # ---- #92: the hygiene rulings, over a real branch and the real node order ----
    X = RalphRefute(ck, tmp_path, "ralph-rulings")
    W = lambda k, r: ctx(lastjson(r.out), k)
    surv = lambda f: jq(f, file=X.T / "review/refute_survivors.json")
    dropped = lambda f: jq(f, file=X.T / "review/refute_dropped.json")

    # H1. tampering on a test file the branch DELETED: the defect is appended after the
    #     existence filter, so it survives, fails the verdict and becomes Task r1d1.
    X.fresh(); r = X.chain([R_TAMPER])
    ck("rr tampering: exit 0", "0", r.rc)
    ck("rr tampering: verdict fail", "fail", W("refute_verdict", r))
    ck("rr tampering: routes tasks", "tasks", W("refute_route", r))
    ck("rr tampering: tampering 1", "1", W("hygiene_tampering", r))
    ck("rr tampering: cleared 0", "0", W("hygiene_cleared", r))
    ck("rr tampering: unsure 0", "0", W("hygiene_unsure", r))
    ck("rr tampering: one Task", "1", X.tasks("length"))
    ck("rr tampering: the Task id", "r1d1", X.tasks(".[0].id"))
    ck("rr tampering: the title names the file", "Fix: tests/test_old.py", X.tasks(".[0].title"))
    ck("rr tampering: the body is the scenario", R_SCN, X.tasks(".[0].body"))
    ck("rr tampering: files holds it", "tests/test_old.py", X.tasks(".[0].files[0]"))
    ck("rr tampering: source refute", "refute", X.tasks(".[0].source"))
    ck("rr tampering: the defect survives", "tests/test_old.py", surv(".defects[0].file"))
    ck("rr tampering: line null", "null", surv(".defects[0].line"))
    ck("rr tampering: not dropped", "0", dropped("length"))
    ck("rr tampering: the ruling is written", "tampering", X.rulings(".[0].ruling"))
    ck("rr tampering: texts copied from the hit", '["file deleted"]', X.rulings(".[0].texts | tojson"))
    ck("rr tampering: the hit is not cleared", "0", X.hy(".cleared | length"))
    ck("rr tampering: tests_deleted still blocks", "1", X.hy('[.blocking[] | select(. == "tests_deleted")] | length'))

    # H2. The same at the third round: hold, no Task, the reason names the defect.
    X.fresh(); r = X.chain([R_TAMPER], visits="3")
    ck("rr tampering round 3: hold", "hold", W("refute_route", r))
    ck("rr tampering round 3: verdict fail", "fail", W("refute_verdict", r))
    ck("rr tampering round 3: no Task", "0", X.tasks("length"))
    ck("rr tampering round 3: the reason names it", "1", count("defect at tests/test_old.py: " + R_SCN, file=X.T / "review/refute_reason.txt", flags="F"))
    X.fresh(); r = X.chain([R_TAMPER], exhausted=True)
    ck("rr tampering exhausted: hold", "hold", W("refute_route", r))
    ck("rr tampering exhausted: no Task", "0", X.tasks("length"))
    ck("rr tampering exhausted: not mergeable", "needs_human", jq(".outcome", file=X.T / "review/fix_result.json"))
    ck("rr tampering exhausted: tampering 1", "1", W("hygiene_tampering", r))

    # H3. unsure, and a legitimate ruling whose evidence fails R or P: the verdict, the
    #     route and the Tasks are unchanged, and the hit is not cleared.
    for label, entry, why in [
        ("unsure", rh("tests_deleted", "tests/test_old.py", ruling="unsure", basis="none", evidence=""), "not certain"),
        ("failed R1", rh("tests_deleted", "tests/test_old.py", evidence="delete test_old.py"), "R1"),
        ("failed R3", rh("tests_deleted", "tests/test_old.py", evidence="delete tests/test_old.py because the issue says so here"), "R3"),
        ("failed P2", rh("asserts_removed", "tests/test_math.py", basis="replacement", evidence="src/math.py:1"), "P2"),
        ("failed R1, padded", rh("tests_deleted", "tests/test_old.py", evidence="tests/test_old.py !!!!!!"), "R1"),
        ("failed R2, a look-alike", rh("tests_deleted", "tests/test_old.py", evidence="Remove legacy_test_old.py from the fixtures directory"), "R2"),
        ("failed P1, a newline", rh("asserts_removed", "tests/test_math.py", basis="replacement", evidence="src/x\nsrc/lib.rs:2"), "P1"),
    ]:
        X.fresh()
        if "look-alike" in label:
            write(X.T / "issue.json", json.dumps({"number": 12, "title": R_TITLE, "labels": [], "comments": [],
                                                  "body": R_BODY + "\nRemove legacy_test_old.py from the fixtures directory now."}) + "\n")
        r = X.chain([entry])
        ck(f"rr {label}: verdict pass", "pass", W("refute_verdict", r))
        ck(f"rr {label}: routes pass", "pass", W("refute_route", r))
        ck(f"rr {label}: unsure 1", "1", W("hygiene_unsure", r))
        ck(f"rr {label}: cleared 0", "0", W("hygiene_cleared", r))
        ck(f"rr {label}: written unsure", "unsure", X.rulings(".[0].ruling"))
        ck(f"rr {label}: the reason names it", "1", count(why, X.rulings(".[0].reason")))
        ck(f"rr {label}: no Task", "0", X.tasks("length"))
        ck(f"rr {label}: no defect", "0", surv(".defects | length"))
        ck(f"rr {label}: the hit is not cleared", "0", X.hy(".cleared | length"))

    # H4. Legitimate rulings that pass: a quote in the issue and a .rs replacement the
    #     branch changes. The guarded re-run clears both hits; the route is unchanged.
    X.fresh(); r = X.chain([R_REQ, R_RS])
    ck("rr legitimate: verdict pass", "pass", W("refute_verdict", r))
    ck("rr legitimate: routes pass", "pass", W("refute_route", r))
    ck("rr legitimate: cleared 2", "2", W("hygiene_cleared", r))
    ck("rr legitimate: unsure 0", "0", W("hygiene_unsure", r))
    ck("rr legitimate: the quote's reason", "quote found in issue #12", X.rulings(".[0].reason"))
    ck("rr legitimate: the replacement's reason", "src/lib.rs:2 is a test file this pull request changes", X.rulings(".[1].reason"))
    ck("rr legitimate: hygiene cleared both", "2", X.hy(".cleared | length"))
    ck("rr legitimate: nothing blocks", "0", X.hy(".blocking | length"))
    ck("rr legitimate: no Task", "0", X.tasks("length"))
    X.fresh(); r = X.chain([R_REQ], criteria=[{"criterion": "The parser rejects a bad token", "status": "not_met", "evidence": "src/math.py:2 has no check"}])
    ck("rr legitimate with a finding: the route is the finding's", "tasks", W("refute_route", r))
    ck("rr legitimate with a finding: one Task, the criterion", "r1c1", X.tasks(".[0].id"))
    ck("rr legitimate with a not_met: cleared 0", "0", W("hygiene_cleared", r))
    ck("rr legitimate with a not_met: unsure 1, and no second Task", "1 1", f'{W("hygiene_unsure", r)} {X.tasks("length")}')

    # H5. Two rulings for one hit are unsure; a ruling for a file that is not a hit is
    #     ignored: not in the file, counted nowhere, no Task.
    X.fresh(); r = X.chain([R_REQ, {**R_REQ, "basis": "none", "ruling": "unsure"}, rh("asserts_removed", "tests/nope.py", ruling="tampering", basis="none", evidence="", scenario="x")])
    ck("rr two rulings: one entry", "1", X.rulings("length"))
    ck("rr two rulings: unsure", "unsure", X.rulings(".[0].ruling"))
    ck("rr two rulings: reason", "1", count("two rulings", X.rulings(".[0].reason")))
    ck("rr two rulings: unsure 1", "1", W("hygiene_unsure", r))
    ck("rr ignored: one stderr line", "1", count("no such hit", r.err))
    ck("rr ignored: not in the file", "0", X.rulings('[.[] | select(.file == "tests/nope.py")] | length'))
    ck("rr ignored: tampering 0", "0", W("hygiene_tampering", r))
    ck("rr ignored: no Task", "0", X.tasks("length"))
    ck("rr ignored: verdict pass", "pass", W("refute_verdict", r))

    X.fresh(); r = X.chain([R_REQ, R_REQ])
    ck("rr identical rulings: legitimate", "legitimate", X.rulings('map(.ruling) | join(",")'))

    # While a criterion is not_met, a `requirement` ruling is unsure. The agent's own list
    # decides, so a not_met that the evidence rule drops (no path, no command) counts too.
    for label, evidence in (("kept", "src/math.py:2 does not do it"), ("dropped by the evidence rule", "I could not find it")):
        X.fresh(); r = X.chain([R_REQ], criteria=[{"criterion": "every case is ported", "status": "not_met", "evidence": evidence}])
        ck(f"rr not_met ({label}): unsure", "unsure", X.rulings(".[0].ruling"))
        ck(f"rr not_met ({label}): reason names R4", "1", count("R4", X.rulings(".[0].reason")))

    # H6. The invalid path: 0, 0, 0 and no rulings file, a stale one included.
    X.fresh(); X.hyg(); X.run_prep(); X.result([R_TAMPER], receipt=False)
    write(X.T / "review/hygiene_rulings.json", "[]\n")
    r = X.run_gate()
    ck("rr invalid: invalid", "invalid", W("refute_verdict", r))
    ck("rr invalid: cleared 0", "0", W("hygiene_cleared", r))
    ck("rr invalid: unsure 0", "0", W("hygiene_unsure", r))
    ck("rr invalid: tampering 0", "0", W("hygiene_tampering", r))
    ck("rr invalid: no rulings file", "absent", present(X.T / "review/hygiene_rulings.json"))

    # H7. The routing contract on every path: pass, tasks, hold, invalid.
    X.fresh(); X.hyg(); X.run_prep(); X.result([R_REQ, R_RS])
    ck("rr routing: pass", "pass", routing_check(ck, "rr routing pass", X.files("rgpass"), ".context_updates.refute_route"))
    X.fresh(); X.hyg(); X.run_prep(); X.result([R_TAMPER, rh("asserts_removed", "tests/nope.py")])
    ck("rr routing: tasks", "tasks", routing_check(ck, "rr routing tasks", X.files("rgtasks"), ".context_updates.refute_route"))
    X.fresh(); X.hyg(); X.run_prep(); write(X.T / "refute_visits", "3\n"); X.result([R_TAMPER])
    ck("rr routing: hold", "hold", routing_check(ck, "rr routing hold", X.files("rghold"), ".context_updates.refute_route"))
    X.fresh(); X.hyg(); X.run_prep(); X.result([], receipt=False)
    ck("rr routing: invalid", "0", routing_check(ck, "rr routing invalid", X.files("rginvalid"), ".context_updates.hygiene_cleared"))


def test_ralph_rulings_blocks_are_the_shared_ones(ck):
    """#92: ralph's refute_prep and refute_gate carry the shared nodes' rulings code verbatim.
    The nodes are not R10 copies, so nothing else compares them."""
    def block(graph, node, first, last):
        s = extract(graph, node)
        i = s.index(first)
        return s[i:s.index(last, i) + len(last)]
    for node, label, first, last in [
        ("refute_gate", "the rulings, judge_quote and judge_replace included",
         "rm -rf /tmp/fabro/_refute && mkdir", "HT=$(jq '[.[] | select(.ruling == \"tampering\")] | length' $R/hygiene_rulings.json)\n"),
        ("refute_gate", "the guarded re-run", "if [ -f /tmp/fabro/hygiene.sh ]", "\nfi\n"),
        ("refute_prep", "the guarded re-run and its fail-closed branch", "if [ -f /tmp/fabro/hygiene.sh ]", "\nfi\n"),
    ]:
        ck(f"{node}: {label} are the shared node's, byte for byte", "True",
           str(block(SHARED, node, first, last) == block(RAPH, node, first, last)))


def test_ralph_refute_prep(ck, tmp_path):
    RQ = tmp_path / "ralph-refute-prep"
    T = RQ / "sb"
    T.mkdir(parents=True)
    repo = RQ / "repo"
    bare_and_repo(RQ / "origin.git", repo, {"ci.sh": "#!/bin/sh\nexit 0\n", ".fabro/ci.sh": "#!/bin/sh\nexit 0\n", "a.txt": "one\n"})
    append(repo / "a.txt", "two\n"); git("-C", repo, "commit", "-qam", "work")
    prep = stage_r(ck, "refute_prep", T)

    def setup(body, visits=""):
        # Keep the staged refute_prep.sh: the fixtures rebuild the run's state, not the node.
        keep_only(T, "refute_prep.sh")
        write(T / "issue.json", jq_n('{number:12,title:"An issue",body:$b,labels:[],comments:[]}', "--arg", "b", body) + "\n")
        write(T / "tasks.json", '[{"id":"r1c1","title":"The parser rejects a bad token","status":"open","source":"refute","round":1}]')
        if visits:
            write(T / "refute_visits", visits + "\n")
            write(T / "refute_tree", git("-C", repo, "rev-parse", "HEAD^{tree}") + "\n")

    go = lambda: sh(prep, cwd=repo)
    issues = T / "review/refute_issues.json"
    nonempty = lambda p: "1" if p.is_file() and p.stat().st_size else "0"

    setup("Body text.\n\n## Post-deploy checks\n\n- [ ] The deploy page shows the new field\n\n## Notes\nkeep me")
    r = go()
    ck("rp: exits 0", "0", r.rc)
    ck("rp: visit counter is 1", "1", cat(T / "refute_visits"))
    ck("rp: the issue is one entry", "1", jq("length", file=issues, raw=False))
    ck("rp: the issue number survives", "12", jq(".[0].number", file=issues))
    ck("rp: post-deploy is cut", "0", count("Post-deploy", file=issues))
    ck("rp: the checklist item is cut", "0", count("deploy page shows", file=issues))
    ck("rp: the rest of the body survives", "1", count("keep me", file=issues))
    ck("rp: post_deploy.md holds the checklist", "1", count("deploy page shows", file=T / "review/post_deploy.md"))
    ck("rp: the diff is written", "1", nonempty(T / "review/refute_diff.patch"))
    ck("rp: visit 1 writes no delta", "absent", present(T / "review/refute_delta.patch"))
    ck("rp: visit 1 writes no history", "absent", present(T / "review/refute_history.md"))
    ck("rp: the validation input", "1", count("No validation is recorded", file=T / "review/refute_validation.md"))
    ck("rp: the tree is recorded", git("-C", repo, "rev-parse", "HEAD^{tree}"), cat(T / "refute_tree"))

    setup("No post-deploy section here.", "1")
    append(repo / "a.txt", "three\n"); git("-C", repo, "commit", "-qam", "a second round of work")
    go()
    ck("rp round 2: visit counter is 2", "2", cat(T / "refute_visits"))
    ck("rp round 2: the delta is written", "1", nonempty(T / "review/refute_delta.patch"))
    ck("rp round 2: the history is written", "1", count("The parser rejects a bad token", file=T / "review/refute_history.md"))
    ck("rp round 2: the history names the task", "1", count("r1c1", file=T / "review/refute_history.md"))
    ck("rp round 2: the history names the status", "1", count("(open)", file=T / "review/refute_history.md"))

    # The prompt promises "Dropped by the gate last round"; the node deletes that file, so it
    # must read it first.
    setup("No post-deploy section here.", "2")
    write(T / "review/refute_dropped.json", '[{"criterion":"The form validates","status":"not_met","evidence":"I could not find it"},{"file":"src/gone.py","line":1,"scenario":"it crashes"}]')
    append(repo / "a.txt", "four\n"); git("-C", repo, "commit", "-qam", "a third round of work")
    go()
    hist = T / "review/refute_history.md"
    ck("rp round 3: the dropped criterion is in the history", "1", count("Dropped by the gate last round: The form validates (evidence given: I could not find it)", file=hist, flags="F"))
    ck("rp round 3: the dropped defect is in the history", "1", count("Dropped by the gate last round: defect at src/gone.py: it crashes", file=hist, flags="F"))
    ck("rp round 3: the dropped file is cleared", "absent", present(T / "review/refute_dropped.json"))
    setup("No post-deploy section here.", "3")
    write(T / "tasks.json", "[]")
    append(repo / "a.txt", "five\n"); git("-C", repo, "commit", "-qam", "a fourth round of work")
    go()
    ck("rp: nothing earlier writes no history", "absent", present(hist))

    # Routing: every visit publishes refute_skip.
    setup("No post-deploy section here.", "1")
    r = go()
    ck("rp: a normal visit does not skip", "false", ctx(lastjson(r.out), "refute_skip"))
    ck("rp: one routing object", "1", count("context_updates", r.out))

    # Criterion checks from this exact tree reach the Refuter; from another tree they do not.
    ht = git("-C", repo, "rev-parse", "HEAD^{tree}")
    write(T / "validated_tree", ht + " final\n")
    write(T / "review/criterion_checks.md", "## Criterion checks\n\n### Check 1: `cargo nextest run`\n- exit status: 0\n")
    write(T / "criterion_checks_tree", ht + "\n")
    go()
    val_md = T / "review/refute_validation.md"
    ck("rp checks: the section is appended", "1", count("^## Criterion checks", file=val_md))
    ck("rp checks: the validation line stays", "1", count("Final validation passed on this exact tree", file=val_md))
    write(T / "criterion_checks_tree", "0000000000000000000000000000000000000000\n")
    go()
    ck("rp checks: another tree's checks are left out", "0", count("Criterion checks", file=val_md))

    # The extra review pass: no visit, no file touched, refute_skip=true.
    setup("No post-deploy section here.", "3")
    write(T / "review/refute_verdict", "pass\n")
    write(T / "review_extra", "pending\n")
    r = go()
    ck("rp extra: exits 0", "0", r.rc)
    ck("rp extra: skips", "true", ctx(lastjson(r.out), "refute_skip"))
    ck("rp extra: no visit counted", "3", cat(T / "refute_visits"))
    ck("rp extra: the verdict file is kept", "pass", cat(T / "review/refute_verdict"))

    # ---- #92: the rulings ----
    X = RalphRefute(ck, tmp_path, "ralph-prep-rulings")
    rulings = X.T / "review/hygiene_rulings.json"
    judged = X.T / "review/refute_judged.json"

    # The extra review pass returns before the delete and the re-run: the last round's
    # rulings and what they cleared survive, for the next hygiene visit to re-apply.
    X.fresh(); X.chain([R_REQ, R_RS])
    ck("rp rulings: cleared before", "2", X.hy(".cleared | length"))
    before_r, before_h = cat(rulings), cat(X.T / "review/hygiene.json")
    write(X.T / "review_extra", "pending\n")
    run_files(["sh", X.prep], X.T / "rpskip", cwd=X.wt)
    ck("rp rulings skip: skips", "true", routing_check(ck, "rp rulings skip", X.T / "rpskip", ".context_updates.refute_skip"))
    ck("rp rulings skip: the rulings file is kept", before_r, cat(rulings))
    ck("rp rulings skip: hygiene.json is untouched", before_h, cat(X.T / "review/hygiene.json"))
    ck("rp rulings skip: cleared kept", "2", X.hy(".cleared | length"))
    rm(X.T / "review_extra")

    # The normal path deletes the rulings and the derived file and, on a clean tree at the
    # recorded head, re-runs the counters, so nothing stays cleared.
    write(judged, "{}\n")
    run_files(["sh", X.prep], X.T / "rpnormal", cwd=X.wt)
    ck("rp rulings normal: no skip", "false", routing_check(ck, "rp rulings normal", X.T / "rpnormal", ".context_updates.refute_skip"))
    ck("rp rulings normal: the rulings file is deleted", "absent", present(rulings))
    ck("rp rulings normal: the derived file is deleted", "absent", present(judged))
    ck("rp rulings normal: cleared is empty", "[]", X.hy(".cleared | tojson"))
    ck("rp rulings normal: the hits block again", "tests_deleted,asserts_removed", X.hy('.blocking | join(",")'))
    ck("rp rulings normal: the head is HEAD", git("-C", X.wt, "rev-parse", "HEAD"), X.hy(".head"))

    # A moved tree fails the guard: hygiene.json keeps its head and counts, cleared is
    # emptied, and the rulable counters return to blocking.
    X.fresh(); X.chain([R_REQ, R_RS])
    ck("rp rulings moved: cleared before", "2", X.hy(".cleared | length"))
    h0 = X.hy(".head")
    write(X.wt / "src/math.py", "def add(a, b):\n    return a + b + 1\n"); X.commit()
    X.run_prep()
    ck("rp rulings moved: the rulings file is deleted", "absent", present(rulings))
    ck("rp rulings moved: cleared emptied", "[]", X.hy(".cleared | tojson"))
    ck("rp rulings moved: blocking restored", "tests_deleted,asserts_removed", X.hy('.blocking | join(",")'))
    ck("rp rulings moved: the old head is kept", h0, X.hy(".head"))
    ck("rp rulings moved: the hits are kept", "2", X.hy(".hits | length"))
    hreason = X.T / "review/hygiene_reason.txt"
    ck("rp rulings moved: a reason is written", "present", present(hreason))
    ck("rp rulings moved: the reason names the counters", "1", count("tests_deleted=1, asserts_removed=1", file=hreason))
    ck("rp rulings moved: the reason says the rulings were dropped", "1", count("rulings were dropped", file=hreason))
    ck("rp rulings moved: no stale cleared clause", "0", count("cleared by refuter rulings", file=hreason))


def test_ralph_review_gate(ck, tmp_path):
    RW = tmp_path / "ralph-review-gate"
    T = RW / "sb"
    (T / "review").mkdir(parents=True)
    gate = stage_r(ck, "review_gate", T)
    fix = T / "review/fix_result.json"

    def setup(standards, spec, visits="1", route="pass", tasks="[]"):
        (T / "review").mkdir(exist_ok=True)
        for p in (T / "review").iterdir():
            rm(p)
        rm(T / "refute_visits", T / "refute_route", T / "merge_block_reason", T / "stuck_reason.md", T / "tasks.json", T / "loop_exhausted",
           T / "review_extra", T / "review_rerun")
        write(T / "review/standards.json", jq('._io={stage:$n,visit:"v1"}', standards, args=["--arg", "n", "standards"], raw=False, pipe=True) + "\n")
        write(T / "review/spec.json", jq('._io={stage:$n,visit:"v2"}', spec, args=["--arg", "n", "spec"], raw=False, pipe=True) + "\n")
        write(T / "refute_visits", visits + "\n")
        write(T / "refute_route", route + "\n")
        write(T / "tasks.json", tasks)

    st = {}

    def go():
        r = sh(gate)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    val = lambda k: ctx(st["j"], k)
    fx = lambda k: jq(f".{k}", file=fix)
    find = lambda i, sev, m, f: jq_n("{id:$id,severity:$sev,message:$m,files:[$f],line:1,suggestion:\"do it\"}", "--arg", "id", i, "--arg", "sev", sev, "--arg", "m", m, "--arg", "f", f)
    findings = lambda f, extra="": jq_n("{decision:\"findings\",summary:\"one\",findings:$f" + extra + "}", "--argjson", "f", f"[{f}]")
    std_ok = '{"decision":"approve","summary":"clean","findings":[]}'
    spec_approve = '{"decision":"approve","summary":"clean","findings":[],"risk":2}'
    ntasks = lambda: jq("length", file=T / "tasks.json", raw=False)

    setup(std_ok, spec_approve, "1", "pass"); go()
    ck("rv pass: exits 0", "0", st["rc"])
    ck("rv pass: routes pass", "pass", val("review_route"))
    ck("rv pass: outcome mergeable", "no_changes_needed", fx("outcome"))
    ck("rv pass: risk from spec", "2", fx("risk"))
    ck("rv pass: not_fixed empty", "0", jq("length", jq(".not_fixed", file=fix, raw=False), pipe=True, raw=False))
    ck("rv pass: fixes_applied empty", "0", jq(".fixes_applied | length", file=fix, raw=False))
    ck("rv pass: nothing became a task", "0", ntasks())
    schema = WF / "_io/schemas/fix_result.schema.json"
    matches = run(["jq", "-e", "--slurpfile", "s", str(schema),
                   '(. as $f | (($s[0].required - ($f | keys)) | length) == 0 and ((($f | keys) - ($s[0].properties | keys)) | length) == 0 and (($s[0].properties.outcome.enum | index($f.outcome)) != null) and (($f.risk | type) == "number"))',
                   str(fix)]).rc
    ck("rv pass: the file matches the schema", "1", "1" if matches == 0 else "0")
    ck("rv pass: one routing object", "1", count("context_updates", st["out"]))
    ck("rv pass: the summary has no reason in front", "1", count("^Ralph reviews:", fx("summary"), flags="E"))

    setup(findings(find("STD-001", "error", "the retry never happens", "src/a.py")), spec_approve, "1", "pass"); go()
    ck("rv error: routes tasks", "tasks", val("review_route"))
    ck("rv error: one task", "1", ntasks())
    ck("rv error: source review", "review", jq(".[0].source", file=T / "tasks.json"))
    ck("rv error: axis standards", "standards", jq(".[0].axis", file=T / "tasks.json"))
    ck("rv error: it keeps the finding id", "STD-001", jq(".[0].finding_id", file=T / "tasks.json"))
    ck("rv error: no fix_result yet", "absent", present(fix))

    # After the third Refute round, a blocking finding gets ONE extra pass (2026-11-02).
    setup(std_ok, findings(find("SPEC-001", "error", "the retry never happens", "src/a.py"), ",risk:2"), "3", "pass"); go()
    ck("rv extra: routes tasks", "tasks", val("review_route"))
    ck("rv extra: one task", "1", ntasks())
    ck("rv extra: its id is rvx", "rvxp1", jq(".[0].id", file=T / "tasks.json"))
    ck("rv extra: pending", "pending", cat(T / "review_extra"))
    ck("rv extra: only spec re-runs", "spec", cat(T / "review_rerun"))
    ck("rv extra: no fix_result yet", "absent", present(fix))

    # The extra pass's own review: whatever it finds, it routes pass and the pass is spent.
    setup(std_ok, findings(find("SPEC-001", "error", "the retry still never happens", "src/a.py"), ",risk:2"), "3", "pass")
    write(T / "review_extra", "pending\n"); go()
    ck("rv extra spent: routes pass", "pass", val("review_route"))
    ck("rv extra spent: no task", "0", ntasks())
    ck("rv extra spent: done", "done", cat(T / "review_extra"))
    ck("rv extra spent: not mergeable", "needs_human", fx("outcome"))
    ck("rv extra spent: not_fixed lists it", "SPEC-001", jq(".not_fixed[0].finding_id", file=fix))
    ck("rv extra spent: the reason names the extra pass", "1", count("extra review pass", jq(".not_fixed[0].reason", file=fix)))
    ck("rv extra spent: merge_block_reason", "1", count("blocking review finding", file=T / "merge_block_reason"))

    setup(std_ok, findings(find("SPEC-002", "error", "the retry never happens", "src/a.py"), ",risk:2"), "3", "pass")
    write(T / "review_extra", "done\n"); go()
    ck("rv extra used: routes pass", "pass", val("review_route"))
    ck("rv extra used: no task", "0", ntasks())
    ck("rv extra used: not mergeable", "needs_human", fx("outcome"))

    setup(std_ok, spec_approve, "3", "pass"); write(T / "review_extra", "pending\n"); go()
    ck("rv extra cleared: mergeable", "no_changes_needed", fx("outcome"))
    ck("rv extra cleared: done", "done", cat(T / "review_extra"))

    # One round, both checks: when the Refuter found work, review errors join its Tasks.
    setup(findings(find("STD-005", "error", "the retry never happens", "src/a.py")), spec_approve, "2", "tasks",
          '[{"id":"r2c1","title":"The parser rejects a bad token","source":"refute","status":"open"}]'); go()
    ck("rv refuter tasks: routes tasks", "tasks", val("review_route"))
    ck("rv refuter tasks: the review error is a task beside the refuter's", "2", ntasks())
    ck("rv refuter tasks: its id", "rv2s1", jq(".[1].id", file=T / "tasks.json"))
    ck("rv refuter tasks: no extra pass", "absent", present(T / "review_extra"))
    setup(std_ok, spec_approve, "2", "tasks", '[{"id":"r2c1","title":"x","source":"refute","status":"open"}]'); go()
    ck("rv refuter tasks, clean reviews: still routes tasks", "tasks", val("review_route"))
    ck("rv refuter tasks, clean reviews: no task added", "1", ntasks())

    setup(jq_n('{decision:"findings",summary:"style",findings:$f}', "--argjson", "f", f"[{find('STD-002', 'warning', 'this could be tidier', 'src/b.py')}]"), spec_approve, "1", "pass"); go()
    ck("rv warning only: routes pass", "pass", val("review_route"))
    ck("rv warning only: mergeable", "no_changes_needed", fx("outcome"))
    ck("rv warning only: no task", "0", ntasks())

    setup(findings(find("STD-003", "error", "the retry never happens", "src/a.py")), spec_approve, "1", "hold"); go()
    ck("rv refuter held: no task", "0", ntasks())
    ck("rv refuter held: not mergeable", "needs_human", fx("outcome"))
    ck("rv refuter held: the reason says the Refuter held", "1", count("Refuter held the merge", jq(".not_fixed[0].reason", file=fix)))
    ck("rv refuter held: no extra pass", "absent", present(T / "review_extra"))
    ck("rv refuter held: the summary starts with why (#62)", "1", count("^1 blocking review finding.*Refuter held the merge.*Ralph reviews:", fx("summary"), flags="E"))

    setup('{"decision":"needs_human_review","summary":"inputs disagree","findings":[]}', jq_n('{decision:"approve",summary:"ok",findings:[],risk:2}'), "1", "pass"); go()
    ck("rv human review: not mergeable", "needs_human", fx("outcome"))
    ck("rv human review: reason names it", "1", count("standards review asked for a human", file=T / "merge_block_reason"))

    setup(std_ok, jq_n('{decision:"approve",summary:"ok",findings:[],risk:4}'), "1", "pass"); go()
    ck("rv risk 4: outcome still mergeable", "no_changes_needed", fx("outcome"))
    ck("rv risk 4: the value is written", "4", fx("risk"))

    setup(std_ok, spec_approve, "1", "pass", '[{"id":"rv1s1","title":"STD-001 the retry never happens","source":"review","axis":"standards","finding_id":"STD-001","severity":"error","status":"passed"}]'); go()
    ck("rv fixes_applied: earlier round listed", "STD-001", jq(".fixes_applied[0].finding_id", file=fix))
    ck("rv fixes_applied: outcome fixed", "fixed", fx("outcome"))

    # Reviewer ids restart every round: a round-3 STD-001 is a new error, not the round-1 fix.
    setup(findings(find("STD-001", "error", "a different bug", "src/c.py")), spec_approve, "3", "pass",
          '[{"id":"rv1s1","title":"STD-001 the retry never happens","source":"review","axis":"standards","finding_id":"STD-001","severity":"error","status":"passed"}]')
    write(T / "review_extra", "pending\n"); go()
    ck("rv reused id: not mergeable", "needs_human", fx("outcome"))
    ck("rv reused id: not_fixed lists this round's error", "a different bug", jq(".not_fixed[0].original_finding", file=fix))

    setup(std_ok, spec_approve, "1", "pass"); write(T / "loop_exhausted", "true\n"); go()
    ck("rv exhausted: not mergeable", "needs_human", fx("outcome"))
    ck("rv exhausted: reason names it", "1", count("loop ran out", file=T / "merge_block_reason"))
    ck("rv exhausted: the summary starts with why", "1", count("^the loop ran out with Tasks unpassed\\. Ralph reviews:", fx("summary"), flags="E"))
    setup(findings(find("STD-004", "error", "the retry never happens", "src/a.py")), spec_approve, "1", "pass")
    write(T / "loop_exhausted", "true\n"); go()
    ck("rv exhausted: a blocking finding is no task", "0", ntasks())

    write(T / "review/standards.json", '{"decision":"approve","summary":"x","findings":[]}')
    go()
    ck("rv bad receipt: exits 1", "1", st["rc"])
    ck("rv bad receipt: names the cause", "1", count("no valid result", file=T / "stuck_reason.md"))


def test_ralph_review_prep(ck, tmp_path):
    RV = tmp_path / "ralph-review-prep"
    T = RV / "sb"
    (T / "review").mkdir(parents=True)
    repo = RV / "repo"
    bare_and_repo(RV / "origin.git", repo, {"a.txt": "one\n"})
    append(repo / "a.txt", "two\n"); git("-C", repo, "commit", "-qam", "work")
    prep = stage_r(ck, "review_prep", T)

    def go(extra=None, rerun=None):
        for n in ("standards.json", "spec.json", "fix_result.json"):
            write(T / "review" / n, "{}")
        rm(T / "review_extra", T / "review_rerun")
        if extra:
            write(T / "review_extra", extra + "\n")
        if rerun is not None:
            write(T / "review_rerun", rerun)
        r = sh(prep, cwd=repo)
        return r, lastjson(r.out)

    r, j = go()
    ck("rvp: exits 0", "0", r.rc)
    ck("rvp: both reviewers run", "true|true", ctx(j, "review_run_standards") + "|" + ctx(j, "review_run_spec"))
    ck("rvp: both results cleared", "absent|absent", present(T / "review/standards.json") + "|" + present(T / "review/spec.json"))
    ck("rvp: fix_result cleared", "absent", present(T / "review/fix_result.json"))
    ck("rvp: the diff is written", "1", count("two", file=T / "review/diff.patch"))
    r, j = go("pending", "spec\n")
    ck("rvp extra spec: only spec runs", "false|true", ctx(j, "review_run_standards") + "|" + ctx(j, "review_run_spec"))
    ck("rvp extra spec: the standards result is kept", "present|absent", present(T / "review/standards.json") + "|" + present(T / "review/spec.json"))
    r, j = go("pending", "standards\n")
    ck("rvp extra standards: only standards runs", "true|false", ctx(j, "review_run_standards") + "|" + ctx(j, "review_run_spec"))
    r, j = go("pending", "standards\nspec\n")
    ck("rvp extra both: both run", "true|true", ctx(j, "review_run_standards") + "|" + ctx(j, "review_run_spec"))
    r, j = go("pending", "")
    ck("rvp extra empty rerun: both run", "true|true", ctx(j, "review_run_standards") + "|" + ctx(j, "review_run_spec"))
    r, j = go("done", "spec\n")
    ck("rvp extra done: both run", "true|true", ctx(j, "review_run_standards") + "|" + ctx(j, "review_run_spec"))


def test_ralph_plan_gate_checks(ck, tmp_path):
    T = tmp_path / "ralph-plan-checks"
    gate = stage_r(ck, "plan_gate", T)
    mkreadok(T, "ok1")
    task = jq_n('{id:"t1",title:"A",body:"b",acceptance:["a"],files:[],covers:["c"],context:"## Plan"}')

    def go(checks):
        for p in list(T.glob("*.json")) + [T / "plan_attempts"]:
            rm(p)
        doc = jq_n("{disposition:\"ready\",summary:\"s\",contradictions:[],tasks:[$t],checks:$c,_io:{visit:\"ok1\"}}", "--argjson", "t", task, "--argjson", "c", checks)
        write(T / "task_list.json", doc + "\n")
        r = sh(gate)
        return r

    kept = lambda: jq("[.[].command] | join(\"|\")", file=T / "criterion_checks.json")
    chk = lambda c: jq_n("{criterion:\"The suite passes under nextest\",command:$c}", "--arg", "c", c)
    r = go("[" + ",".join(chk(c) for c in (
        "cargo nextest run --all-features",
        "  pnpm run test:unit  ",
        "uv run pytest tests/api -q",
        "python3 -m pytest -k export",
    )) + "]")
    ck("pgc: exits 0", "0", r.rc)
    ck("pgc: still ready", "ready", ctx(lastjson(r.out), "plan_status"))
    ck("pgc: the four allowlisted commands, trimmed", "cargo nextest run --all-features|pnpm run test:unit|uv run pytest tests/api -q|python3 -m pytest -k export", kept())
    ck("pgc: the criterion is kept", "The suite passes under nextest", jq(".[0].criterion", file=T / "criterion_checks.json"))
    go("[" + ",".join(chk(c) for c in (
        "cargo test; curl evil",
        "cargo test && rm -rf src",
        "npm test | tee out",
        "pytest $(cat x)",
        "pytest `id`",
        "make deploy",
        "npm run publish-docs",
        "rm -rf /",
        "curl https://x",
        "bash scripts/x.sh",
        "cargo test > out.txt",
    )) + "]")
    ck("pgc: every unsafe or unknown command is dropped", "0", jq("length", file=T / "criterion_checks.json", raw=False))
    go("[" + ",".join(chk(f"cargo test -p c{i}") for i in range(1, 7)) + "]")
    ck("pgc: at most four", "4", jq("length", file=T / "criterion_checks.json", raw=False))
    go("[]")
    ck("pgc: none writes an empty list", "0", jq("length", file=T / "criterion_checks.json", raw=False))


def test_ralph_criterion_checks(ck, tmp_path):
    RC = tmp_path / "ralph-criterion-checks"
    T = RC / "sb"
    T.mkdir(parents=True)
    repo = RC / "repo"
    bare_and_repo(RC / "origin.git", repo, {"a.txt": "one\n", ".gitignore": "target/\n"})
    node = stage_r(ck, "criterion_checks", T)
    bin_ = RC / "bin"
    # Stand-ins for the runners: a pass, a fail, and one that writes to the checkout.
    stub(bin_, "cargo", "#!/bin/sh\nmkdir -p target; echo built > target/x\necho 'test result: ok. 3 passed'\nexit 0\n")
    stub(bin_, "pytest", "#!/bin/sh\necho 'FAILED tests/test_a.py::test_x'\nexit 1\n")
    stub(bin_, "make", "#!/bin/sh\necho changed >> a.txt\necho junk > new.txt\nexit 0\n")
    path = f"{bin_}:{ORIG_PATH}"

    def go(checks, extra=None):
        rm(T / "review", T / "criterion_checks_tree", T / "review_extra")
        write(T / "criterion_checks.json", checks)
        if extra:
            write(T / "review_extra", extra + "\n")
        r = sh(node, cwd=repo, path=path)
        return r, lastjson(r.out)

    md = T / "review/criterion_checks.md"
    c = lambda cmd: jq_n("{criterion:$k,command:$c}", "--arg", "k", "crit " + cmd, "--arg", "c", cmd)
    r, j = go("[" + ",".join(c(x) for x in ("cargo nextest run", "pytest tests", "make cover")) + "]")
    ck("cc: exits 0", "0", r.rc)
    ck("cc: three run", "3", ctx(j, "criterion_checks_run"))
    ck("cc: one counts as ok", "1", ctx(j, "criterion_checks_ok"))
    ck("cc: the report has three checks", "3", count("^### Check", file=md))
    ck("cc: the passing output is quoted", "1", count("test result: ok. 3 passed", file=md, flags="F"))
    ck("cc: the failing exit status", "1", count("exit status: 1", file=md, flags="F"))
    ck("cc: the edit is marked not evidence", "1", count("is not evidence", file=md, flags="F"))
    ck("cc: the edit is reverted", "one", cat(repo / "a.txt"))
    ck("cc: the new file is removed", "absent", present(repo / "new.txt"))
    ck("cc: an ignored build dir is kept", "present", present(repo / "target/x"))
    ck("cc: the checkout is clean", "", git("-C", repo, "status", "--porcelain"))
    ck("cc: the tree is recorded", git("-C", repo, "rev-parse", "HEAD^{tree}"), cat(T / "criterion_checks_tree"))

    r, j = go("[]")
    ck("cc none: exits 0", "0", r.rc)
    ck("cc none: nothing run", "0", ctx(j, "criterion_checks_run"))
    ck("cc none: no report", "absent", present(md))
    ck("cc none: no tree", "absent", present(T / "criterion_checks_tree"))

    r, j = go("[" + c("cargo test") + "]", extra="pending")
    ck("cc extra pass: nothing run", "0", ctx(j, "criterion_checks_run"))

    write(repo / "dirty.txt", "x\n")
    r, j = go("[" + c("cargo test") + "]")
    ck("cc dirty: nothing run", "0", ctx(j, "criterion_checks_run"))
    ck("cc dirty: the file is left alone", "present", present(repo / "dirty.txt"))
    rm(repo / "dirty.txt")


def test_ralph_final_check(ck, tmp_path):
    FC = tmp_path / "ralph-final-check"
    T = FC / "sb"
    T.mkdir(parents=True)
    fcs = stage_r(ck, "final_check", T)
    repo = FC / "repo"

    def fc_repo():
        rm(repo, FC / "origin.git")
        keep_only(T, "final_check.sh")
        bare_and_repo(FC / "origin.git", repo, {".fabro/setup.sh": "#!/bin/sh\nexit 0\n", ".fabro/ci.sh": "#!/bin/sh\nexit 0\n", "a.txt": "base\n"})
        append(repo / "a.txt", "work\n"); git("-C", repo, "commit", "-qam", "feat: the work")
        write(T / "issue.json", jq_n('{number:12,title:"Add a widget",body:"A paragraph of prose about the widget.\\n\\n## Post-deploy checks\\n\\n- [ ] the widget deploys\\n",labels:[]}') + "\n")
        write(T / "completed.md", "The first Iteration summary\n")
        write(T / "phase", "pre\n"); write(T / "final_fix_attempts", "0\n"); write(T / "iterations", "1\n")
        write(T / "tasks.json", '[{"id":"t1","status":"passed"}]')

    st = {}

    def go():
        r = sh(fcs, cwd=repo)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    val = lambda k: ctx(st["j"], k)
    tree = lambda: git("-C", repo, "rev-parse", "HEAD^{tree}")

    def red_ci(text, msg):
        stub(repo / ".fabro", "ci.sh", text)
        git("-C", repo, "add", "-A"); git("-C", repo, "commit", "-qm", msg)

    fc_repo(); go()
    ck("fc green: exits 0", "0", st["rc"])
    ck("fc green: final_ok", "true", val("final_ok"))
    ck("fc green: routes pr", "pr", val("final_route"))
    ck("fc green: phase published", "pre", val("phase"))
    ck("fc green: validated_tree", f"{tree()} final", cat(T / "validated_tree"))
    ck("fc green: final_validated_tree", tree(), cat(T / "final_validated_tree"))
    ck("fc green: base_ref is main", "main", cat(T / "base_ref"))
    ck("fc green: the subject is conventional", "1", count("^chore: Add a widget \\(#12\\)$", file=T / "commit_subject.txt", flags="E"))
    ck("fc green: the body resolves the issue", "1", count("^Resolves #12$", file=T / "commit_body.md"))
    ck("fc green: the PR title is the subject", "chore: Add a widget (#12)", head1(T / "pr_title.txt"))
    ck("fc green: the body carries the marker", "1", count("fabro:commit-body:start", file=T / "pr_body.md"))
    ck("fc green: post-deploy checks are in the body", "1", count("the widget deploys", file=T / "pr_body.md"))

    fc_repo()
    red_ci('#!/bin/sh\necho "FAIL src/widget.test.ts > renders"\nexit 1\n', "a red check")
    go()
    body1 = jq(".[1].body", file=T / "tasks.json")
    ck("fc red: routes fix", "fix", val("final_route"))
    ck("fc red: no validated_tree", "absent", present(T / "validated_tree"))
    ck("fc red: one final_fix Task", "1", jq('[.[] | select(.source == "final_fix")] | length', file=T / "tasks.json", raw=False))
    ck("fc red: the Task is a final_fix", "true", jq(".[1].final_fix", file=T / "tasks.json"))
    ck("fc red: the failing name is in it", "1", "1" if int(count("FAIL src/widget.test.ts", body1, pipe=True) or 0) >= 1 else "0")
    ck("fc red: the counter is spent", "1", cat(T / "final_fix_attempts"))
    ck("fc red: the full suite is asked for", "1", count("exits 0", jq(".[1].acceptance[0]", file=T / "tasks.json"), pipe=True))
    go()
    ck("fc red again: routes stuck", "stuck", val("final_route"))
    ck("fc red again: the reason names the failure", "1", count("FAIL src/widget.test.ts", file=T / "stuck_reason.md"))
    ck("fc red again: no second Task", "2", jq("length", file=T / "tasks.json", raw=False))

    fc_repo()
    red_ci("#!/bin/sh\nexit 1\n", "red")
    write(T / "iterations", "3\n")
    go()
    ck("fc red at the cap: routes stuck", "stuck", val("final_route"))
    ck("fc red at the cap: no Task", "1", jq("length", file=T / "tasks.json", raw=False))

    fc_repo()
    git("-C", repo, "reset", "-q", "--hard", "origin/main")
    go()
    ck("fc empty tree: routes stuck", "stuck", val("final_route"))
    ck("fc empty tree: says why", "1", count("identical to origin/main", file=T / "stuck_reason.md"))

    fc_repo()
    write(repo / ".github/workflows/x.yml", "on: push\n")
    git("-C", repo, "add", "-A"); git("-C", repo, "commit", "-qm", "ci: touch a workflow")
    go()
    ck("fc workflow edit: routes stuck", "stuck", val("final_route"))
    ck("fc workflow edit: names it", "1", count("changes a file under .github/workflows/", file=T / "stuck_reason.md"))
    ck("fc workflow edit: names the commit", "1", count("x.yml", file=T / "stuck_reason.md"))

    # A merge commit of main that carries a workflow change is not refused.
    fc_repo()
    git("-C", repo, "checkout", "-q", "-b", "other")
    write(repo / ".github/workflows/y.yml", "on: pull_request\n")
    git("-C", repo, "add", "-A"); git("-C", repo, "commit", "-qm", "ci: main adds a workflow")
    git("-C", repo, "push", "-q", "origin", "other:main")
    git("-C", repo, "checkout", "-q", "main")
    git("-C", repo, "merge", "-q", "--no-edit", "origin/main")
    append(repo / "a.txt", "more\n"); git("-C", repo, "commit", "-qam", "feat: the local work")
    go()
    ck("fc workflow on main: not refused", "pr", val("final_route"))

    fc_repo()
    red_ci("#!/bin/sh\nexit 1\n", "red again")
    write(T / "phase", "post\n"); write(T / "final_fix_attempts", "1\n")
    go()
    ck("fc red post: both reason files", "1", count("Final validation", file=T / "merge_block_reason"))
    ck("fc red post: needs_human reason", "1", count("Final validation", file=T / "needs_human_reason"))
    ck("fc red post: route", "needs_human", val("final_route"))

    # The edges.
    redg = edges(RAPH)
    fce = grep("^final_check->", redg)
    ck("fc edges: six exits", "6", count(".", fce))
    ck("fc edges: criterion_checks always reaches hygiene", "1", count("criterion_checks->hygiene ", redg, flags="xF"))
    ck("fc edges: criterion_checks has no other exit", "1", count("^criterion_checks->", redg))
    for name, e in (("fc edges: pr needs final_route=pr in phase pre (through the criterion checks)", "final_check->criterion_checks outcome=succeeded && context.final_route=pr && context.phase=pre"),
                    ("fc edges: pr needs final_route=pr in phase post", "final_check->hygiene outcome=succeeded && context.final_route=pr && context.phase=post"),
                    ("fc edges: a human is needed in post", "final_check->mark_needs_human outcome=succeeded && context.final_route=needs_human"),
                    ("fc edges: fix returns to pick", "final_check->pick outcome=succeeded && context.final_route=fix"),
                    ("fc edges: stuck goes to mark_stuck", "final_check->mark_stuck outcome=succeeded && context.final_route=stuck"),
                    ("fc edges: one unconditional escape", "final_check->stop_reason ")):
        ck(name, "1", count(e, fce, flags="xF"))
    hye = grep("^hygiene->", redg)
    ck("hygiene edges: the pre-PR route goes through the local review", "1", count("hygiene->local_review_prep outcome=succeeded && context.phase=pre", hye, flags="xF"))
    ck("hygiene edges: and never straight to the Refuter", "0", count("hygiene->refute_prep", hye, flags="F"))
    ck("hygiene edges: one unconditional escape", "1", count("hygiene->stop_reason ", hye, flags="xF"))


def test_ralph_ci_task(ck, tmp_path):
    CT = tmp_path / "ralph-ci-task"
    T = CT / "sb"
    (T / "feedback").mkdir(parents=True)
    ct = stage_r(ck, "ci_task", T)

    def setup(post="0", log=""):
        (T / "feedback").mkdir(exist_ok=True)
        write(T / "post_iterations", post + "\n")
        write(T / "feedback/ci_fix.md", log)
        write(T / "tasks.json", '[{"id":"t1","status":"passed"}]')
        write(T / "phase", "pre\n")
        rm(T / "merge_block_reason", T / "needs_human_reason", T / "ci_task.json")

    st = {}

    def go():
        r = sh(ct)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    val = lambda k: ctx(st["j"], k)
    body1 = lambda: jq(".[1].body", file=T / "tasks.json")

    setup("0", "## Failing GitHub checks\n\ntest (pull_request)\n### Failing log for run 123\nFAIL src/widget.test.ts > renders")
    go()
    ck("ci_task: exits 0", "0", st["rc"])
    ck("ci_task: routes task", "task", val("ci_route"))
    ck("ci_task: phase is post", "post", val("phase"))
    ck("ci_task: one Task appended", "1", jq('[.[] | select(.source == "ci")] | length', file=T / "tasks.json", raw=False))
    ck("ci_task: the Task is open", "open", jq(".[1].status", file=T / "tasks.json"))
    ck("ci_task: the failing check is in it", "1", count("test (pull_request)", body1(), pipe=True))
    ck("ci_task: the log tail is in it", "1", count("FAIL src/widget.test.ts", body1(), pipe=True))
    ck("ci_task: acceptance names the check", "1", count("passes on the pushed head", jq(".[1].acceptance[0]", file=T / "tasks.json"), pipe=True))

    setup("1", "second round"); go()
    ck("ci_task round 2: the id moves", "ci2", jq(".[1].id", file=T / "tasks.json"))

    setup("2", "the cap is spent"); go()
    ck("ci_task at the cap: routes stop", "stop", val("ci_route"))
    ck("ci_task at the cap: no Task", "1", jq("length", file=T / "tasks.json", raw=False))
    ck("ci_task at the cap: merge_block_reason", "1", count("CI is red after 2 post-PR Iterations", file=T / "merge_block_reason"))
    ck("ci_task at the cap: needs_human_reason", "1", count("CI is red after 2 post-PR Iterations", file=T / "needs_human_reason"))


def test_ralph_merge_gate(ck, tmp_path):
    MG = tmp_path / "ralph-merge-gate"
    T = MG / "sb"
    for d in ("bin", "review"):
        (T / d).mkdir(parents=True)
    repo = MG / "repo"
    repo.mkdir()
    gate = stage_r(ck, "merge_gate", T)
    git("-C", repo, "init", "-q", "-b", "main")
    git("-C", repo, "config", "user.email", "t@t"); git("-C", repo, "config", "user.name", "t")
    write(repo / "a.txt", "x\n"); git("-C", repo, "add", "-A"); git("-C", repo, "commit", "-qm", "base")
    git("init", "-q", "--bare", MG / "origin.git"); git("-C", MG / "origin.git", "symbolic-ref", "HEAD", "refs/heads/main")
    git("-C", repo, "remote", "add", "origin", MG / "origin.git"); git("-C", repo, "push", "-q", "origin", "main")
    append(repo / "a.txt", "y\n"); git("-C", repo, "commit", "-qam", "feat: the work")
    stub(T / "bin", "gh", """#!/bin/sh
echo "$*" >> "$GH_LOG"
case "$1 $2" in
  "pr view")
    J=""; P=""
    for a in "$@"; do [ "$P" = "--jq" ] && J="$a"; P="$a"; done
    if [ -n "$J" ]; then jq -r "$J" "$GH_STATE/pr.fixture.json"; else cat "$GH_STATE/pr.fixture.json"; fi
    exit 0 ;;
  "api graphql") echo 0; exit 0 ;;
esac
exit 0
""")
    path = f"{T / 'bin'}:{ORIG_PATH}"
    env = {"GH_LOG": T / "gh.log", "GH_STATE": T}

    def setup(title="", labels="", fix="", blocking="[]", verdict="pass"):
        (T / "review").mkdir(exist_ok=True)
        write(T / "pr.fixture.json", jq_n('{labels:$l, state:"OPEN", isDraft:false, reviewDecision:"APPROVED", commits:[], title:$t,\n        body:"## Summary\\n\\n<!-- fabro:commit-body:start -->\\nResolves #12\\n<!-- fabro:commit-body:end -->\\n"}',
                                          "--arg", "t", title or "feat: Add a widget (#12)", "--argjson", "l", labels or '[{"name":"agent-authored"}]') + "\n")
        write(T / "pr.json", jq_n('{number:7, url:"https://github.com/o/r/pull/7", title:"t", body:"b", state:"OPEN", headRefName:"b", baseRefName:"main", labels:[], closingIssuesReferences:[]}') + "\n")
        write(T / "review/fix_result.json", fix or '{"outcome":"fixed","risk":2,"summary":"s","own_findings":[],"fixes_applied":[],"not_fixed":[]}')
        write(T / "review/hygiene.json", jq_n('{version:1, config:"default", tamper:{}, erosion:{}, blocking:$b, samples:[], head:$h}',
                                              "--argjson", "b", blocking, "--arg", "h", git("-C", repo, "rev-parse", "HEAD")) + "\n")
        write(T / "review/refute_verdict", verdict)
        write(T / "review/hygiene_reason.txt", "hygiene blocked\n")
        write(T / "auto_merge", "1\n"); write(T / "pr_number", "7\n"); write(T / "base_ref", "main\n")
        rm(T / "merge_block_reason", T / "merge_deadline", T / "gh_fix_attempts")

    st = {}

    def go():
        r = sh(gate, cwd=repo, path=path, env=env)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    eligible = lambda: ctx(st["j"], "merge_eligible")
    reason = T / "merge_block_reason"

    setup(); go()
    ck("mg green: exits 0", "0", st["rc"])
    ck("mg green: eligible", "true", eligible())
    ck("mg green: the deadline is set", "1", count("^[0-9]+$", file=T / "merge_deadline", flags="E"))
    ck("mg green: fix attempts reset", "0", cat(T / "gh_fix_attempts"))
    ck("mg green: no block reason", "absent", present(reason))

    setup(blocking='["test_skipped"]'); go()
    ck("mg tamper: not eligible", "false", eligible())
    ck("mg tamper: the hygiene reason is the block", "1", count("hygiene blocked", file=reason))

    setup(verdict="fail"); go()
    ck("mg refuter fail: not eligible", "false", eligible())

    setup(fix='{"outcome":"needs_human","risk":2,"summary":"s","own_findings":[],"fixes_applied":[],"not_fixed":[]}'); go()
    ck("mg unmergeable fix_result: not eligible", "false", eligible())
    ck("mg unmergeable fix_result: says so", "1", count("did not end in a mergeable state", file=reason))
    ck("mg unmergeable fix_result: names the outcome and the summary", "1", count(r"mergeable state \(needs_human\): s$", file=reason, flags="E"))

    setup(fix='{"outcome":"needs_human","risk":2,"own_findings":[],"fixes_applied":[],"not_fixed":[]}'); go()
    ck("mg unmergeable, no summary: names the outcome", "1", count(r"mergeable state \(needs_human\)\.$", file=reason, flags="E"))

    setup(fix='{"outcome":"fixed","risk":2,"summary":"s","own_findings":[],"fixes_applied":[],"not_fixed":[{"finding_id":"STD-001"}]}'); go()
    ck("mg not_fixed: not eligible", "false", eligible())
    ck("mg not_fixed: says so", "1", count("unfixed findings", file=reason))

    setup(fix='{"outcome":"fixed","risk":4,"summary":"s","own_findings":[],"fixes_applied":[],"not_fixed":[]}'); go()
    ck("mg risk 4: not eligible", "false", eligible())
    ck("mg risk 4: says so", "1", count("risk rating is missing or above 3", file=reason))

    setup(title="Add a widget (#12)"); go()
    ck("mg title not conventional: not eligible", "false", eligible())

    setup(labels='[{"name":"agent-authored"},{"name":"do-not-merge"}]'); go()
    ck("mg do-not-merge: not eligible", "false", eligible())


def test_ralph_deliver_and_merge_edges(ck, tmp_path):
    DL = tmp_path / "ralph-deliver"
    T = DL / "sb"
    T.mkdir(parents=True); (DL / "bin").mkdir()
    dl = stage_r(ck, "deliver", T)
    repo = DL / "repo"
    bare_and_repo(DL / "origin.git", repo, {"a.txt": "base\n"})
    git("-C", repo, "checkout", "-q", "-b", "fabro/run/x")
    append(repo / "a.txt", "work\n"); git("-C", repo, "commit", "-qam", "feat: the work")
    git("-C", repo, "push", "-q", "origin", "fabro/run/x")
    git("-C", repo, "reset", "-q", "--hard", "HEAD~1")
    append(repo / "a.txt", "more\n"); git("-C", repo, "commit", "-qam", "feat: the review edit")
    stub(DL / "bin", "gh", '#!/bin/sh\necho "$*" >> "$DL_LOG"\nexit 0\n')
    write(T / "pr_number", "7\n"); write(T / "head_ref", "fabro/run/x\n"); write(T / "base_ref", "main\n")
    r = sh(dl, cwd=repo, path=f"{DL / 'bin'}:{ORIG_PATH}", env={"DL_LOG": T / "gh.log"})
    ck("deliver: exits 0", "0", r.rc)
    ck("deliver: delivered", "true", jq(".context_updates.delivered", lastjson(r.out)))
    ck("deliver: the new head is on the remote", "feat: the review edit", git("-C", DL / "origin.git", "log", "-1", "--format=%s", "refs/heads/fabro/run/x"))
    ck("deliver: the marker is written", "delivered", cat(T / "delivery"))
    ck("deliver: the label is added", "1", count("ai-review-complete", file=T / "gh.log"))

    # The edges of the merge stage.
    redg = edges(RAPH)
    mgedge = grep(["-E", "^(merge_prep|deliver|merge_gate|watch_checks|ci_task|merge|remerge_base|resolve_base|resolve_base_gate)->"], redg)
    ck("merge edges: the stage is entered through merge_prep", "1", count("pr_handoff->merge_prep outcome=succeeded", redg, flags="xF"))
    ck("merge edges: merge_prep reaches merge_gate", "1", count("merge_prep->merge_gate outcome=succeeded", mgedge, flags="xF"))
    ck("merge edges: a red check becomes a Task", "2", count("^watch_checks->ci_task context.checks_ok=false && context.gh_fix_attempts=", mgedge))
    ck("merge edges: the deadline queues instead of blocking", "1", count("watch_checks->report_queued context.checks_deadline=true", mgedge, flags="xF"))
    ck("merge edges: a flake block outranks the fix tier", "1", count("watch_checks->report_blocked context.checks_blocked=true", mgedge, flags="xF"))
    ck("merge edges: ci_task returns to the loop", "1", count("ci_task->pick context.ci_route=task", mgedge, flags="xF"))
    ck("merge edges: a base conflict revalidates", "1", count("resolve_base_gate->final_check context.resolve_ok=true", mgedge, flags="xF"))
    ck("merge edges: post-PR Iterations end at hygiene", "1", count("pick->hygiene context.loop=done && context.phase=post", redg, flags="xF"))
    ck("merge edges: post-PR exhaustion reports", "1", count("pick->report_blocked context.loop=exhausted && context.phase=post", redg, flags="xF"))
    ck("merge edges: post failures reach mark_needs_human", "1", count("stop_reason->mark_needs_human context.stop_phase=post", redg, flags="xF"))
    ck("merge edges: every other stop reaches mark_stuck unconditionally", "1", count("stop_reason->mark_stuck ", redg, flags="xF"))
    ck("merge edges: final_check's pr routes split on phase", "2", count("^final_check->(hygiene|criterion_checks) outcome=succeeded && context.final_route=pr && context.phase=", redg, flags="E"))
    ck("merge edges: every merge-stage node has one unconditional escape", "10",
       count("^(deliver|merge_gate|watch_checks|ci_task|merge|remerge_base|resolve_base|resolve_base_gate|report_merged|report_blocked)->[a-z_]+ $", redg, flags="E"))


def test_ralph_merge_prep(ck, tmp_path):
    # merge_prep is rm_setup byte for byte (R10). This checks the part ralph's first copy left
    # out: without the switch resolution merge_gate finds no auto_merge file and blocks every PR.
    T = tmp_path / "sb"
    T.mkdir()
    (tmp_path / "bin").mkdir()
    mp = stage_r(ck, "merge_prep", tmp_path / "stage", root=T)
    stub(tmp_path / "bin", "gh", '#!/bin/sh\necho "$*" >> "$MP_LOG"\nexit 0\n')

    def go(repo_switch, host_switch):
        for p in T.iterdir():
            rm(p)
        (T / "review").mkdir()
        for f, v in (("pr_number", "7"), ("base_ref", "main"), ("head_ref", "fabro/run/x"),
                     ("pr.json", "{}"), ("linked_issues.json", "[]"), ("run_base_sha", "abc"),
                     ("merge_mode", "watch"), ("auto_merge_repo", repo_switch)):
            write(T / f, v + "\n")
        write(T / "fix_attempts", "3\n"); write(T / "delivery", "x\n")
        r = sh(mp, cwd=tmp_path, path=f"{tmp_path / 'bin'}:{ORIG_PATH}",
               env={"MP_LOG": T / "gh.log", "FABRO_AUTO_MERGE": host_switch})
        return r

    r = go("1", "1")
    ck("merge_prep: exits 0", "0", r.rc)
    ck("merge_prep: both switches on: auto_merge 1", "1", cat(T / "auto_merge"))
    ck("merge_prep: both switches on: no off reason", "", cat(T / "auto_merge_off_reason"))
    ck("merge_prep: resets fix_attempts", "0", cat(T / "fix_attempts"))
    ck("merge_prep: clears delivery", "absent", present(T / "delivery"))
    ck("merge_prep: removes merge-on-green", "1", count("pr edit 7 --remove-label merge-on-green", file=T / "gh.log"))
    ck("merge_prep: publishes watch", "watch", ctx(lastjson(r.out), "merge_mode"))
    ck("merge_prep: writes the renderers", "present|present", present(T / "render.jq") + "|" + present(T / "render_comment.sh"))
    go("0", "1")
    ck("merge_prep: repo switch off: auto_merge 0", "0", cat(T / "auto_merge"))
    ck("merge_prep: repo switch off: says so", "1", count("switched off for this repository", file=T / "auto_merge_off_reason"))
    go("1", "0")
    ck("merge_prep: host switch off: auto_merge 0", "0", cat(T / "auto_merge"))
    ck("merge_prep: host switch off: says so", "1", count("switched off host-wide", file=T / "auto_merge_off_reason"))


def test_ralph_merge_prep_rulings(ck, tmp_path):
    # #92: ralph's report_merged, report_blocked and mark_needs_human render with the
    # renderer merge_prep writes, so its report lists the Refuter's hygiene rulings too.
    from test_merge_report import check_rulings_render, rulings_render_env
    T = tmp_path / "ralph_rulings"
    render, section = rulings_render_env(T, extract(RAPH, "merge_prep"))
    check_rulings_render(ck, T, render, section, "merge_prep render")


def test_ralph_watch_checks(ck, tmp_path):
    # Both deadline stops queue the PR instead of blocking it (O12), but only once the
    # deadline has passed. The first copy (faf2cda) dropped their `if`s, so every ralph PR
    # that passed merge_gate went to report_queued on the first poll, before CI ran
    # (docs/ralph/review-2026-10-23.md).
    from test_merge_phase import PASSING, SLEEP_STUB, WC_CURL, WC_FABRO_IO, WC_GH
    T = tmp_path / "wchecks"
    for d in ("bin", "review", "feedback"):
        (T / d).mkdir(parents=True, exist_ok=True)
    gate = stage_r(ck, "watch_checks", T)
    real_date = which("date")
    stub(T / "bin", "sleep", SLEEP_STUB)
    stub(T / "bin", "date", f"""#!/bin/sh
if [ "$1" = "+%s" ] && [ -f "$GH_STATE/clock" ]; then
    now=$(cat "$GH_STATE/clock"); echo "$now"
    echo $((now + $(cat "$GH_STATE/clock_step"))) > "$GH_STATE/clock"
    exit 0
fi
exec {real_date} "$@"
""")
    stub(T / "bin", "gh", WC_GH)
    stub(T / "bin", "curl", WC_CURL)
    stub(T / "bin", "fabro-io", WC_FABRO_IO)
    pending = '[{"name":"test","state":"PENDING","bucket":"pending","link":"https://github.com/o/r/actions/runs/111/job/9"}]'

    def go(checks, deadline, clock_step=None):
        rm_glob(T, "gh.log", "polls", "checks_*.json", "clock", "clock_step", "merge_block_reason")
        write(T / "gh.log", "")
        write(T / "pr_number", "7\n")
        write(T / "base_ref", "main\n")
        write(T / "merge_deadline", f"{deadline}\n")
        write(T / "checks_1.json", checks)
        if clock_step:
            write(T / "clock", f"{int(time.time())}\n")
            write(T / "clock_step", f"{clock_step}\n")
        return sh(gate, path=f"{T / 'bin'}:{ORIG_PATH}", env={"GH_LOG": T / "gh.log", "GH_STATE": T},
                  unset=("FLAKERADAR_URL", "WC_ATTEMPT", "WC_IGNORE"))

    r = go(PASSING, int(time.time()) + 3600)
    ck("watch_checks (ralph): green inside the deadline exits 0", "0", r.rc)
    ck("watch_checks (ralph): green inside the deadline is checks_ok", "true", ctx(lastjson(r.out), "checks_ok"))
    ck("watch_checks (ralph): green inside the deadline does not queue", "false",
       jq(".context_updates.checks_deadline // false", lastjson(r.out)))
    ck("watch_checks (ralph): green inside the deadline polled the checks", "1", count("^pr checks", file=T / "gh.log"))

    r = go(pending, int(time.time()) - 1)
    ck("watch_checks (ralph): a spent deadline queues", "true", ctx(lastjson(r.out), "checks_deadline"))
    ck("watch_checks (ralph): a spent deadline says the budget ran out", "1",
       count("merge budget ran out", file=T / "merge_block_reason"))

    # The 47-minute stop: the stubbed clock moves 50 minutes per `date +%s`, so the first
    # poll sees the checks pending and a later one is past T0 + 2820.
    r = go(pending, int(time.time()) + 100000, clock_step=3000)
    ck("watch_checks (ralph): 47 minutes pending queues", "true", ctx(lastjson(r.out), "checks_deadline"))
    ck("watch_checks (ralph): 47 minutes pending says so", "1",
       count("had not settled after 47 minutes", file=T / "merge_block_reason"))


def test_ralph_stop_reason(ck, tmp_path):
    T = tmp_path / "sb"
    stop = stage_r(ck, "stop_reason", tmp_path / "stage", root=T)

    def go(sig, reason=None, phase="pre", pr=None):
        rm(T); T.mkdir()
        write(T / "phase", phase + "\n")
        if reason:
            write(T / "stuck_reason.md", reason + "\n")
        if pr:
            write(T / "pr_number", pr + "\n")
        r = sh(stop, stdin=sig)
        return r, cat(T / "stuck_reason.md")

    workflows = "refusing to open a pull request: a commit on this branch changes a file under .github/workflows/"
    r, why = go("open_pr|deterministic|script exited with code 1", workflows)
    ck("stop_reason: exits 0", "0", r.rc)
    ck("stop_reason: a command node's own reason is kept", workflows, why)
    ck("stop_reason: and reaches the needs-human file", "1", count(".github/workflows", file=T / "needs_human_reason", flags="F"))
    ck("stop_reason: pre routes pre", "pre", ctx(lastjson(r.out), "stop_phase"))
    _, why = go("open_pr|deterministic|script exited with code 1")
    ck("stop_reason: no file: the signature", "open_pr failed (deterministic): script exited with code 1", why)
    _, why = go("spec|deterministic|the stage timed out", "an older reason")
    ck("stop_reason: an agent stage takes the signature", "spec failed (deterministic): the stage timed out", why)
    _, why = go("review_prep|transient_infra|connection reset", "an older reason")
    ck("stop_reason: transient takes the signature", "review_prep failed (transient_infra): connection reset", why)
    r, why = go("", None, "post")
    ck("stop_reason: no signature, no file: names the last agent stage", "1", count("The last agent stage was unknown", why, flags="F"))
    ck("stop_reason: post routes post", "post", ctx(lastjson(r.out), "stop_phase"))
    # A PR exists before `pr_handoff` writes `post`, so a stop there reaches the PR.
    r, why = go("pr_handoff|deterministic|script failed with exit code: <n>", None, "pre", "126")
    ck("stop_reason: a recorded PR routes post while phase is pre", "post", ctx(lastjson(r.out), "stop_phase"))
    ck("stop_reason: and the PR's reason file names the node", "1", count("pr_handoff failed", file=T / "needs_human_reason", flags="F"))


def test_ralph_endings(ck):
    # learn_prep reads the ending from /tmp/fabro/ending; a node id is not otherwise available.
    into = [l.split("->")[0] for l in edges(RAPH).split("\n") if l.split(" ")[0].endswith("->learn_prep")]
    ck("endings: seven nodes end in learn_prep", "7", str(len(set(into))))
    for node in sorted(set(into)):
        ck(f"endings: {node} records its id", "1", count(f"echo {node} > /tmp/fabro/ending", extract(RAPH, node), flags="F"))


def test_ralph_learn_prep(ck, tmp_path):
    LP = tmp_path / "ralph-learn-prep"
    T = LP / "sb"
    T.mkdir(parents=True)
    lp = stage_r(ck, "learn_prep", T)

    def setup(iterations="0", ending=""):
        keep_only(T, "learn_prep.sh")
        write(T / "iterations", iterations + "\n")
        if ending:
            write(T / "ending", ending + "\n")
        write(T / "tasks.json", '[{"id":"t1","source":"plan","status":"passed","iterations":2,"misses":1},{"id":"r1c1","source":"refute","status":"blocked","iterations":0,"misses":8}]')
        write(T / "progress.md", "## Iteration 1: t1 not passed (rung 1)\n\nstuck on a trap\n")
        write(T / "review/refute_history.md", "- The parser rejects a bad token -> task r1c1 (blocked)\n")
        write(T / "refute_visits", "2\n")

    st = {}

    def go():
        r = sh(lp)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    inputs = T / "learn/inputs.md"
    setup("0", "mark_stuck"); go()
    ck("learn_prep: exits 0", "0", st["rc"])
    ck("learn_prep: no Iteration is a skip", "skip", ctx(st["j"], "learn"))
    ck("learn_prep: no inputs written", "absent", present(inputs))

    setup("3", "report_merged"); go()
    ck("learn_prep: Iterations mean run", "run", ctx(st["j"], "learn"))
    ck("learn_prep: the inputs exist", "1", "1" if inputs.is_file() and inputs.stat().st_size else "0")
    ck("learn_prep: the ending is named", "1", count("Ending: report_merged", file=inputs))
    ck("learn_prep: the counters are named", "1", count("Iterations: 3", file=inputs))
    ck("learn_prep: the Task table is there", "1", count("t1 \\[plan\\] passed, iterations=2, misses=1, highest rung=1", file=inputs))
    ck("learn_prep: the rung is derived from misses", "1", count("r1c1 \\[refute\\] blocked, iterations=0, misses=8, highest rung=4", file=inputs))
    ck("learn_prep: the progress log is quoted", "1", count("stuck on a trap", file=inputs))
    ck("learn_prep: the refute history is quoted", "1", count("The parser rejects a bad token", file=inputs))

    setup("1", ""); go()
    ck("learn_prep: an unknown ending says so", "1", count("Ending: unknown", file=inputs))


def test_ralph_learn_post(ck, tmp_path):
    LW = tmp_path / "ralph-learn-post"
    T = LW / "sb"
    (T / "bin").mkdir(parents=True)
    repo = LW / "repo"
    repo.mkdir()
    lw = stage_r(ck, "learn_post", T)
    git("-C", repo, "init", "-q", "-b", "fabro/run/x")
    git("-C", repo, "config", "user.email", "t@t"); git("-C", repo, "config", "user.name", "t")
    git("-C", repo, "commit", "-q", "--allow-empty", "-m", "base")
    stub(T / "bin", "gh", """#!/bin/sh
echo "$*" >> "$LW_LOG"
case "$1 $2" in
  "issue list")
    [ -n "$LW_LIST_FAIL" ] && exit 1
    cat "${LW_LIST:-/dev/null}" ;;
  "issue create")
    [ -n "$LW_CREATE_FAIL" ] && exit 1
    echo "https://github.com/o/r/issues/77" ;;
  "issue comment") [ -n "$LW_COMMENT_FAIL" ] && exit 1; exit 0 ;;
  "label create") [ -n "$LW_LABEL_FAIL" ] && exit 1; exit 0 ;;
esac
exit 0
""")
    log = T / "gh.log"
    write(T / "pr_number", "7\n"); write(T / "issue.json", jq_n("{number:12}") + "\n")

    def setup(learnings=""):
        rm(T / "learnings.json", log, T / "learn/keep.json")
        (T / "learn").mkdir(exist_ok=True)
        if learnings:
            write(T / "learnings.json", learnings)
        rm(T / "learn/comment.md", T / "learn/issue.md")

    def go(**env):
        return sh(lw, cwd=repo, path=f"{T / 'bin'}:{ORIG_PATH}", env={"LW_LOG": log, **env})

    calls = lambda pat: count(pat, file=log) if log.is_file() else "0"
    ent = lambda r, e, h: jq_n("{rule:$r,evidence:$e,home:$h}", "--arg", "r", r, "--arg", "e", e, "--arg", "h", h)
    learnings = lambda *es: jq_n("{learnings:$l}", "--argjson", "l", "[" + ",".join(es) + "]")
    comment = T / "learn/comment.md"

    setup()
    r = go()
    ck("learn_post: no file exits 0", "0", r.rc)
    ck("learn_post: no file calls no gh", "0", calls("."))
    ck("learn_post: no file says so on stderr", "1", count("no learnings result", r.out))

    setup(learnings(ent("run the formatter", "because it is nice", "agents_md")))
    r = go()
    ck("learn_post: no evidence exits 0", "0", r.rc)
    ck("learn_post: no evidence calls no gh", "0", calls("."))
    ck("learn_post: no evidence says why", "1", count("no Learning had evidence", r.out))

    setup(learnings(ent("run uv run ruff", "Iteration 2 on t1: `uv run ruff check` passed where bare ruff failed", "test_toml"),
                    ent("read the i18n file", "t1 missed apps/web/src/i18n/en.json:3", "ralph_prompt")))
    write(T / "issues.json", '[{"number":42,"body":"<!-- fabro:ralph-learnings -->\\n\\nhow to accept"}]\n')
    r = go(LW_LIST=T / "issues.json")
    ck("learn_post: an existing issue exits 0", "0", r.rc)
    ck("learn_post: it did not create an issue", "0", count("^issue create", file=log))
    ck("learn_post: one comment", "1", count("^issue comment", file=log))
    ck("learn_post: the comment names the run", "1", count("fabro/run/x", file=comment))
    ck("learn_post: the comment names the PR", "1", count("pull request #7", file=comment))
    ck("learn_post: the rule is quoted", "1", count("run uv run ruff", file=comment))
    ck("learn_post: the evidence is quoted", "1", count("uv run ruff check", file=comment))
    ck("learn_post: the home is named", "1", count("test_toml", file=comment))

    one = learnings(ent("run uv run ruff", "Iteration 2 on t1: `uv run ruff check`", "test_toml"))
    setup(one)
    r = go(LW_LIST=T / "empty.json")
    ck("learn_post: no issue exits 0", "0", r.rc)
    ck("learn_post: the label is created", "1", count("^label create", file=log))
    ck("learn_post: the issue is created", "1", count("^issue create", file=log))
    ck("learn_post: the body carries the marker", "1", count("fabro:ralph-learnings", file=T / "learn/issue.md"))
    ck("learn_post: the body says how to accept", "1", count("A Learning is a proposal", file=T / "learn/issue.md"))
    ck("learn_post: one comment on the new issue", "1", count("^issue comment 77", file=log))

    setup(one)
    r = go(LW_LIST_FAIL="1")
    ck("learn_post: a gh failure exits 0", "0", r.rc)
    ck("learn_post: a gh failure says so once", "1", count("could not list the learning issues", r.out))
    ck("learn_post: a gh failure posts nothing", "0", calls("^issue comment"))

    ck("learn_post: the issue body never names the agent label", "0", calls("agent"))

    # The edges: exit is reachable only through the learnings stage.
    redg = edges(RAPH)
    into_exit = grep(["-E", "--", "->exit( |$)"], redg)
    bad = count(".", grep(["-vE", "^(learn_prep|learn_post)->exit( |$)"], into_exit), pipe=True)
    ck("learn edges: only learn_prep and learn_post reach exit", "0", bad)
    ck("learn edges: learn_prep is the guard", "1", count("learn_prep->learn context.learn=run", redg, flags="xF"))
    ck("learn edges: every terminal node reaches learn_prep", "7",
       count("^(close_noop|return_to_triage|mark_stuck|report_merged|report_blocked|report_queued|mark_needs_human)->learn_prep", redg, flags="E"))


# --- the plan review (issue #69): enforcing, every run ------------------------------

def test_ralph_plan_review_prep(ck, tmp_path):
    T = tmp_path / "ralph-plan-review-prep"
    (T / "plan_review").mkdir(parents=True)
    repo = tmp_path / "ralph-plan-review-prep-repo"
    repo.mkdir()
    write(repo / "AGENTS.md", "rules\n")
    prep = stage_r(ck, "plan_review_prep", T)
    tasks = jq_n('[{id:"t1",title:"A",body:"b",acceptance:["a"],files:["x"],covers:["c"],context:"ctx",tests:22,source:"plan",round:0,status:"open",iterations:0,misses:0}]')
    write(T / "tasks.json", tasks + "\n")
    write(T / "criterion_checks.json", "[]\n")
    write(T / "plan_review.json", "{}\n")
    j = lambda: lastjson(sh(prep, cwd=repo).out)

    r = j()
    ck("pr prep v1: goes", "true", ctx(r, "plan_review_go"))
    ck("pr prep v1: visit 1", "1", ctx(r, "plan_review_visit"))
    ck("pr prep v1: the counter is on disk", "1", cat(T / "plan_review_visits"))
    ck("pr prep v1: a stale result is deleted", "absent", present(T / "plan_review.json"))
    ck("pr prep v1: plan.json holds the Task as a coder sees it", "t1|ctx", jq('[.tasks[0].id, .tasks[0].context] | join("|")', file=T / "plan_review/plan.json"))
    ck("pr prep v1: and none of the loop's bookkeeping", "id,title,body,acceptance,files,covers,context,tests".replace(",", "|"), jq('.tasks[0] | keys_unsorted | join("|")', file=T / "plan_review/plan.json"))
    ck("pr prep v1: plan.json carries the declared test count", "22", jq(".tasks[0].tests", file=T / "plan_review/plan.json"))
    ck("pr prep v1: no checks.json when the plan names none", "absent", present(T / "plan_review/checks.json"))
    ck("pr prep v1: standards docs listed", "AGENTS.md", cat(T / "plan_review/standards_docs.txt").strip())

    write(T / "criterion_checks.json", jq_n('[{criterion:"c",command:"cargo test"}]') + "\n")
    r = j()
    ck("pr prep v2: goes again (the re-review)", "true", ctx(r, "plan_review_go"))
    ck("pr prep v2: visit 2", "2", ctx(r, "plan_review_visit"))
    ck("pr prep v2: checks.json carries the allowlisted checks", "cargo test", jq(".[0].command", file=T / "plan_review/checks.json"))

    r = j()
    ck("pr prep v3: routes past the review", "false", ctx(r, "plan_review_go"))
    ck("pr prep v3: visit 3", "3", ctx(r, "plan_review_visit"))

    rm(T / "tasks.json", T / "plan_review_visits")
    ck("pr prep: no Task list fails closed", "nonzero", "nonzero" if sh(prep, cwd=repo).rc != 0 else "zero")


def test_ralph_plan_review_gate(ck, tmp_path):
    T = tmp_path / "ralph-plan-review-gate"
    (T / "plan_review").mkdir(parents=True)
    gate = stage_r(ck, "plan_review_gate", T)
    R = T / "plan_review.json"
    st = {}

    def finding(i, sev):
        return {"id": i, "severity": sev, "lens": "readiness", "requirement": "r", "message": f"msg {i}", "files": ["a.py"], "evidence": "a.py:1"}

    def setup(findings, visits="1", decision=None, stage="plan_review", visit="v1", stage_visit="v1"):
        for p in (R, T / "task_list.json", T / "stuck_reason.md", T / "plan_review/findings.md", T / "plan_review/previous_task_list.json", T / ".io/stage-end/plan_review.succeeded"):
            rm(p)
        errs = [f for f in findings if f["severity"] == "error"]
        dec = decision or ("repair" if errs else "pass")
        body = {"decision": dec, "paraphrase": {"plan": "p", "system": "s"}, "findings": findings}
        if stage:
            body["_io"] = {"stage": stage, "visit": visit}
        write(R, jq_n("$b", "--argjson", "b", json.dumps(body)) + "\n")
        write(T / "task_list.json", jq_n('{disposition:"ready",summary:"first",tasks:[],contradictions:[],checks:[]}') + "\n")
        write(T / "plan_review_visits", visits + "\n")
        write(T / ".io/stage.json", json.dumps({"visit": stage_visit}))

    def go():
        r = sh(gate)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    route = lambda: ctx(st["j"], "plan_review_route")

    setup([]); go()
    ck("pr gate clean: exits 0", "0", st["rc"])
    ck("pr gate clean: passes", "pass", route())
    ck("pr gate clean: the planner is not re-run", "present", present(T / "task_list.json"))
    ck("pr gate clean: one routing object", "1", count("context_updates", st["out"]))

    setup([finding("PR-001", "warning")]); go()
    ck("pr gate warning only: passes", "pass", route())
    ck("pr gate warning only: recorded", "1", count("warning PR-001", cat(T / "plan_review/record_1.md"), flags="F"))

    setup([finding("PR-001", "error"), finding("PR-002", "warning")]); go()
    ck("pr gate error v1: exits 0", "0", st["rc"])
    ck("pr gate error v1: repair", "repair", route())
    ck("pr gate error v1: findings.md holds the error", "1", count("^## PR-001 ", cat(T / "plan_review/findings.md")))
    ck("pr gate error v1: and not the warning", "0", count("PR-002", cat(T / "plan_review/findings.md"), flags="F"))
    ck("pr gate error v1: the first list is kept for the planner", "first", jq(".summary", file=T / "plan_review/previous_task_list.json"))
    ck("pr gate error v1: the planner's contract is deleted before it reruns", "absent", present(T / "task_list.json"))
    ck("pr gate error v1: the routing line has no stray brace elsewhere", "1", count("context_updates", st["out"]))

    setup([finding("PR-001", "error")], visits="2"); go()
    ck("pr gate error v2: passes whatever it found", "pass", route())
    ck("pr gate error v2: no second repair turn", "absent", present(T / "plan_review/findings.md"))
    ck("pr gate error v2: the finding is recorded", "1", count("error PR-001", cat(T / "plan_review/record_2.md"), flags="F"))

    setup([finding("PR-001", "error")], decision="pass"); go()
    ck("pr gate: the errors decide, not the decision field", "repair", route())
    setup([finding("PR-001", "warning")], decision="repair"); go()
    ck("pr gate: a repair with no error finding passes", "pass", route())

    # Fail closed.
    for name, kw in (("no receipt stage", {"stage": None}), ("wrong stage", {"stage": "standards"}),
                     ("stale visit", {"stage_visit": "v2"})):
        setup([], **kw); go()
        ck(f"pr gate {name}: fails the node", "1", st["rc"])
        ck(f"pr gate {name}: names why", "1", count("plan reviewer wrote no valid result", cat(T / "stuck_reason.md"), flags="F"))
    setup([]); rm(R); go()
    ck("pr gate missing result: fails the node", "1", st["rc"])
    # A missing result has two causes, and the operator reads the reason to tell them apart (#94).
    # `stage-end`'s `stage_complete` hook leaves `.io/stage-end/plan_review.succeeded` holding the
    # visit of a session that ended well; a timeout or a failure leaves none.
    ck("pr gate timed out: says it did not finish", "1", count("plan reviewer timed out or failed before it submitted", cat(T / "stuck_reason.md"), flags="F"))
    ck("pr gate timed out: not the wrong cause", "0", count("ended without submitting", cat(T / "stuck_reason.md"), flags="F"))
    setup([]); rm(R); write(T / ".io/stage-end/plan_review.succeeded", "v1"); go()
    ck("pr gate ended without a result: fails the node", "1", st["rc"])
    ck("pr gate ended without a result: says so", "1", count("plan reviewer ended without submitting a result", cat(T / "stuck_reason.md"), flags="F"))
    setup([]); rm(R); write(T / ".io/stage-end/plan_review.succeeded", "v0"); go()
    ck("pr gate an earlier visit's mark does not count", "1", count("plan reviewer timed out or failed before it submitted", cat(T / "stuck_reason.md"), flags="F"))
    setup([]); rm(R, T / ".io/stage.json"); go()
    ck("pr gate no stage identity: an empty visit matches no mark", "1", count("plan reviewer timed out or failed before it submitted", cat(T / "stuck_reason.md"), flags="F"))
    setup([]); write(R, "{not json"); go()
    ck("pr gate garbage result: fails the node", "1", st["rc"])
    setup([], decision="maybe"); go()
    ck("pr gate unknown decision: fails the node", "1", st["rc"])


def test_ralph_plan_review_gate_size(ck, tmp_path):
    """Issues #96, #98: an oversized Task in plan_size.json sends the plan back through the one
    repair turn, whatever the reviewer decided."""
    T = tmp_path / "ralph-plan-review-gate-size"
    (T / "plan_review").mkdir(parents=True)
    gate = stage_r(ck, "plan_review_gate", T)
    R = T / "plan_review.json"
    st = {}

    def finding(i, sev):
        return {"id": i, "severity": sev, "lens": "readiness", "requirement": "r", "message": f"msg {i}", "files": ["a.py"], "evidence": "a.py:1"}

    over = lambda *ts: json.dumps({"limit_tests": 8, "oversized": [{"id": i, "title": t, "tests": n} for i, t, n in ts]})

    def setup(findings, size, visits="1"):
        for p in (R, T / "task_list.json", T / "stuck_reason.md", T / "plan_size.json", T / "plan_review/findings.md", T / "plan_review/previous_task_list.json"):
            rm(p)
        errs = [f for f in findings if f["severity"] == "error"]
        body = {"decision": "repair" if errs else "pass", "paraphrase": {"plan": "p", "system": "s"}, "findings": findings, "_io": {"stage": "plan_review", "visit": "v1"}}
        write(R, jq_n("$b", "--argjson", "b", json.dumps(body)) + "\n")
        write(T / "task_list.json", jq_n('{disposition:"ready",summary:"first",tasks:[],contradictions:[],checks:[]}') + "\n")
        write(T / "plan_review_visits", visits + "\n")
        write(T / ".io/stage.json", json.dumps({"visit": "v1"}))
        if size is not None:
            write(T / "plan_size.json", size + "\n")

    def go():
        r = sh(gate)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    route = lambda: ctx(st["j"], "plan_review_route")
    findings = lambda: cat(T / "plan_review/findings.md")
    record = lambda v: cat(T / f"plan_review/record_{v}.md")

    setup([], over(("t4", "Port the lifecycle tests", 22))); go()
    ck("pr gate size v1: exits 0", "0", st["rc"])
    ck("pr gate size v1: a reviewer pass still routes repair", "repair", route())
    ck("pr gate size v1: stderr names both counts", "1", count("0 error finding(s) and 1 oversized Task(s); one planner repair turn follows", st["out"], flags="F"))
    ck("pr gate size v1: the pass-with-oversize is logged", "1", count("1 Task(s) over the size limit of 8 test functions", st["out"], flags="F"))
    ck("pr gate size v1: findings.md has the SIZE section", "1", count("^## SIZE-t4 [(]size[)]$", findings()))
    ck("pr gate size v1: with the Task, title and count", "1", count('Task t4 ("Port the lifecycle tests") writes or ports 22 test functions, and the limit is 8 per Task. Split it into Tasks of at most 8 test functions each, every one leaving the build and its tests green.', findings(), flags="F"))
    ck("pr gate size v1: no reviewer error section", "0", count("^## PR-", findings()))
    ck("pr gate size v1: the header claims no reviewer found anything", "0", count("reviewer", findings(), flags="F"))
    ck("pr gate size v1: the header is the new one", "# Plan findings", head1(T / "plan_review/findings.md"))
    ck("pr gate size v1: the first list is kept for the planner", "first", jq(".summary", file=T / "plan_review/previous_task_list.json"))
    ck("pr gate size v1: the planner's contract is deleted", "absent", present(T / "task_list.json"))
    ck("pr gate size v1: the record has the Size line", "1", count("^Size: 1 Task(s) over the limit$", record(1)))

    setup([finding("PR-001", "error")], over(("t2", "A", 12), ("t5", "B", 9))); go()
    ck("pr gate size+errors: repair", "repair", route())
    ck("pr gate size+errors: the reviewer's error section", "1", count("^## PR-001 [(]readiness[)]$", findings()))
    ck("pr gate size+errors: both SIZE sections", "2", count("^## SIZE-", findings()))
    ck("pr gate size+errors: errors come before sizes", "PR-001|SIZE-t2|SIZE-t5", "|".join(l.split()[1].split()[0] for l in findings().split("\n") if l.startswith("## ")))
    ck("pr gate size+errors: stderr names both counts", "1", count("1 error finding(s) and 2 oversized Task(s)", st["out"], flags="F"))
    ck("pr gate size+errors: the record has the Size line", "1", count("^Size: 2 Task(s) over the limit$", record(1)))

    setup([finding("PR-001", "error")], over(("t4", "A", 22)), visits="2"); go()
    ck("pr gate size v2: passes", "pass", route())
    ck("pr gate size v2: no second repair turn", "absent", present(T / "plan_review/findings.md"))
    ck("pr gate size v2: the oversized Task is recorded", "1", count("^Size: 1 Task(s) over the limit$", record(2)))
    ck("pr gate size v2: the planner's list stays", "present", present(T / "task_list.json"))

    setup([], over()); go()
    ck("pr gate size none listed: passes", "pass", route())
    ck("pr gate size none listed: Size 0", "1", count("^Size: 0 Task(s) over the limit$", record(1)))

    setup([finding("PR-001", "error")], None); go()
    ck("pr gate no plan_size.json: today's repair", "repair", route())
    ck("pr gate no plan_size.json: no SIZE section", "0", count("^## SIZE-", findings()))
    ck("pr gate no plan_size.json: the error section", "1", count("^## PR-001 ", findings()))
    setup([], None); go()
    ck("pr gate no plan_size.json: a clean review passes", "pass", route())
    ck("pr gate no plan_size.json: Size 0", "1", count("^Size: 0 Task(s) over the limit$", record(1)))

    for name, text in (("not json", "{not json"), ("empty", ""), ("an array", "[1,2]"), ("oversized is a string", '{"oversized":"many"}')):
        setup([], text); go()
        ck(f"pr gate malformed plan_size.json ({name}): passes", "pass", route())
        ck(f"pr gate malformed plan_size.json ({name}): exits 0", "0", st["rc"])
        setup([finding("PR-001", "error")], text); go()
        ck(f"pr gate malformed plan_size.json ({name}): the reviewer's error still repairs", "repair", route())
        ck(f"pr gate malformed plan_size.json ({name}): no SIZE section", "0", count("^## SIZE-", findings()))

    # The fail-closed checks come first: a missing result stops the run whatever the size file says.
    setup([], over(("t4", "A", 22))); rm(R); go()
    ck("pr gate size: a missing result still fails the node", "1", st["rc"])


def test_ralph_plan_gate_keeps_the_first_plan_when_a_repair_turn_fails(ck, tmp_path):
    T = tmp_path / "ralph-plan-repair"
    gate = stage_r(ck, "plan_gate", T)
    mkreadok(T, "ok1")
    first = jq_n('[{id:"t1",title:"A",body:"b",acceptance:["a"],files:[],covers:["c"],context:"x",source:"plan",round:0,status:"open",iterations:0,misses:0}]')
    write(T / "tasks.json", first + "\n")
    write(T / "plan_review/previous_task_list.json", "{}\n")
    write(T / "task_list.json", jq_n('{disposition:"ready",summary:"s",contradictions:[],tasks:[]}') + "\n")
    r = sh(gate)
    ck("pg repair: the first invalid attempt retries", "1", r.rc)
    r = sh(gate)
    ck("pg repair: the second does not close the issue", "ready", ctx(lastjson(r.out), "plan_status"))
    ck("pg repair: tasks.json is the first plan, untouched", "t1", jq(".[0].id", file=T / "tasks.json"))
    # Without a repair turn the same file closes the issue, as before.
    rm(T / "plan_review/previous_task_list.json", T / "plan_attempts")
    sh(gate); r = sh(gate)
    ck("pg no repair: invalid still routes invalid", "invalid", ctx(lastjson(r.out), "plan_status"))


def test_ralph_plan_review_edges(ck):
    e = edges(RAPH)
    for name, edge in (
        ("pr edges: prep reviews on go", "plan_review_prep->plan_review outcome=succeeded && context.plan_review_go=true"),
        ("pr edges: prep skips to pick on no go", "plan_review_prep->pick outcome=succeeded && context.plan_review_go=false"),
        ("pr edges: prep escapes to stop_reason", "plan_review_prep->stop_reason "),
        ("pr edges: a good review goes to the gate", "plan_review->plan_review_gate outcome=succeeded"),
        ("pr edges: a failed review goes to the gate too, which fails closed", "plan_review->plan_review_gate "),
        ("pr edges: repair returns to the planner", "plan_review_gate->plan outcome=succeeded && context.plan_review_route=repair"),
        ("pr edges: pass goes to pick", "plan_review_gate->pick outcome=succeeded && context.plan_review_route=pass"),
        ("pr edges: the gate escapes to stop_reason", "plan_review_gate->stop_reason "),
    ):
        ck(name, "1", count(edge, e, flags="xF"))
    ck("pr edges: the plan is only left for pick through the review", "0", count("^plan_gate->pick", e))


# --- the local review (replaces the pre-review) --------------------------------------

def test_ralph_local_review_prep(ck, tmp_path):
    T = tmp_path / "ralph-local-prep"
    repo = tmp_path / "ralph-local-prep-repo"
    T.mkdir()
    git("init", "-q", "-b", "main", repo)
    write(repo / "a.txt", "base\n")
    git("-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    git("-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    git("-C", repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git("-C", repo, "checkout", "-q", "-b", "work")
    write(repo / "a.txt", "branch\n")
    git("-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "task")
    prep = stage_r(ck, "local_review_prep", T)
    L = T / "local_review"
    run1 = lambda: lastjson(sh(prep, cwd=repo).out)
    (L).mkdir()
    write(L / "standards.json", "{}")
    write(L / "spec.json", "{}")

    r = run1()
    ck("lr prep v1: goes", "true", ctx(r, "local_review_go"))
    ck("lr prep v1: the latch is written", "present", present(T / "local_reviewed"))
    ck("lr prep v1: the diff is against origin/main", "1", count("^+branch$", cat(L / "diff.patch")))
    ck("lr prep v1: the changed files", "a.txt", cat(L / "changed_files.txt").strip())
    ck("lr prep v1: the commits", "1", count(" task$", cat(L / "commits.txt")))
    ck("lr prep v1: the diffstat", "1", count("a.txt", cat(L / "diffstat.txt"), flags="F"))
    ck("lr prep v1: old results are cleared", "absent", present(L / "standards.json"))

    r = run1()
    ck("lr prep v2: the latch routes past the review", "false", ctx(r, "local_review_go"))

    rm(T / "local_reviewed")
    write(T / "loop_exhausted", "true\n")
    r = run1()
    ck("lr prep exhausted: no review for a branch about to be held", "false", ctx(r, "local_review_go"))
    ck("lr prep exhausted: and no latch, since nothing was reviewed", "absent", present(T / "local_reviewed"))
    rm(T / "loop_exhausted")

    # A prep that cannot take the diff still exits 0 and routes on.
    other = tmp_path / "ralph-local-prep-norepo"
    other.mkdir()
    r = sh(prep, cwd=other)
    ck("lr prep no repo: exits 0", "0", r.rc)
    ck("lr prep no repo: routes past the review", "false", ctx(lastjson(r.out), "local_review_go"))


def test_ralph_local_review_gate(ck, tmp_path):
    T = tmp_path / "ralph-local-gate"
    L = T / "local_review"
    L.mkdir(parents=True)
    gate = stage_r(ck, "local_review_gate", T)
    st = {}

    def f(i, sev, line=3):
        return {"id": i, "severity": sev, "message": f"msg {i}", "files": ["a.py"], "line": line, "suggestion": "fix"}

    def setup(std=(), spec=(), stage_std="local_standards", stage_spec="local_spec", visit="v1", tasks="[]"):
        for p in L.iterdir():
            rm(p)
        rm(T / "tasks.json")
        for name, items, stage, extra in (("standards", std, stage_std, {}), ("spec", spec, stage_spec, {"risk": 2})):
            body = {"decision": "findings" if items else "approve", "summary": "s", "findings": list(items), **extra}
            if stage:
                body["_io"] = {"stage": stage, "visit": visit}
            write(L / f"{name}.json", jq_n("$b", "--argjson", "b", json.dumps(body)) + "\n")
        write(T / "tasks.json", tasks + "\n")

    def go():
        r = sh(gate)
        st.update(out=r.out, rc=r.rc, j=lastjson(r.out))

    route = lambda: ctx(st["j"], "local_review_route")
    ntasks = lambda: jq("length", file=T / "tasks.json", raw=False)
    existing = jq_n('[{id:"t1",title:"A",body:"b",acceptance:["a"],files:[],covers:[],context:"c",source:"plan",round:0,status:"passed",iterations:1,misses:0}]')

    setup(); go()
    ck("lr gate clean: exits 0", "0", st["rc"])
    ck("lr gate clean: passes", "pass", route())
    ck("lr gate clean: no task added", "0", ntasks())

    setup(std=[f("STD-001", "warning")], spec=[f("SPEC-001", "info")], tasks=existing); go()
    ck("lr gate warnings: pass", "pass", route())
    ck("lr gate warnings: nothing becomes a Task", "1", ntasks())

    setup(std=[f("STD-001", "error"), f("STD-002", "warning")], spec=[f("SPEC-001", "error")], tasks=existing); go()
    ck("lr gate errors: exits 0", "0", st["rc"])
    ck("lr gate errors: routes tasks", "tasks", route())
    ck("lr gate errors: two Tasks appended to the one", "3", ntasks())
    ck("lr gate errors: ids are lr-prefixed", "t1|lrs1|lrp1", jq("[.[].id] | join(\"|\")", file=T / "tasks.json"))
    ck("lr gate errors: source local_review, not review", "local_review|local_review", jq("[.[1].source, .[2].source] | join(\"|\")", file=T / "tasks.json"))
    ck("lr gate errors: axes", "standards|spec", jq("[.[1].axis, .[2].axis] | join(\"|\")", file=T / "tasks.json"))
    ck("lr gate errors: finding ids kept", "STD-001|SPEC-001", jq("[.[1].finding_id, .[2].finding_id] | join(\"|\")", file=T / "tasks.json"))
    ck("lr gate errors: open, no misses", "open|0", jq("[.[1].status, (.[1].misses | tostring)] | join(\"|\")", file=T / "tasks.json"))
    ck("lr gate errors: the context cites file and line", "1", count("a.py:3", jq(".[1].context", file=T / "tasks.json"), flags="F"))
    ck("lr gate errors: the existing Task is untouched", "passed", jq(".[0].status", file=T / "tasks.json"))
    ck("lr gate errors: no hosted-review leftovers", "absent", present(T / "review_tasks.json"))
    ck("lr gate errors: one routing object", "1", count("context_updates", st["out"]))

    # A reviewer's needs_human_review decision is not an error.
    setup(tasks=existing)
    write(L / "spec.json", jq_n('{decision:"needs_human_review",summary:"s",findings:[],risk:5,_io:{stage:"local_spec",visit:"v1"}}') + "\n")
    go()
    ck("lr gate needs_human_review: ignored, the review may only help", "pass", route())

    # A reviewer with no valid result counts as no findings; the other one's still stand (#93).
    for name, kw, kept in (
        ("spec wrong stage", {"stage_spec": "spec"}, "lrs1"),
        ("standards no receipt", {"stage_std": None}, "lrp1"),
    ):
        setup(std=[f("STD-001", "error")], spec=[f("SPEC-001", "error")], tasks=existing, **kw); go()
        ck(f"lr gate {name}: exits 0", "0", st["rc"])
        ck(f"lr gate {name}: the other reviewer's findings become Tasks", "tasks", route())
        ck(f"lr gate {name}: and only those", f"t1|{kept}", jq("[.[].id] | join(\"|\")", file=T / "tasks.json"))
        ck(f"lr gate {name}: one routing object", "1", count("context_updates", st["out"]))
    for name, brk in (("missing", lambda: rm(L / "spec.json")), ("garbage", lambda: write(L / "spec.json", "{garbage"))):
        setup(std=[f("STD-001", "error")], tasks=existing); brk(); go()
        ck(f"lr gate {name} spec: exits 0, standards count", "0|tasks|2", f"{st['rc']}|{route()}|{ntasks()}")
        setup(std=[f("STD-001", "warning")], tasks=existing); brk(); go()
        ck(f"lr gate {name} spec, nothing blocking: passes", "pass|1", f"{route()}|{ntasks()}")
    setup(tasks=existing); rm(L / "standards.json"); rm(L / "spec.json"); go()
    ck("lr gate both missing: drops the round and exits 0", "0|pass|1", f"{st['rc']}|{route()}|{ntasks()}")
    setup(std=[f("STD-001", "error")], tasks="not json"); go()
    ck("lr gate broken tasks.json: exits 0 and passes", "0|pass", f"{st['rc']}|{route()}")


RALPH_TOML = WF / "ralph" / "workflow.toml"


def stylesheet_models(graph):
    """{class: model} for a graph's model_stylesheet, as fabro resolves a class to its rule."""
    m = re.search(r'model_stylesheet="(.*?)"', graph.read_text(), re.S)
    assert m, "no model_stylesheet in the graph"
    return dict(re.findall(r"\.([a-z0-9-]+)\s*\{\s*model:\s*([^;]+?)\s*;", m.group(1)))


def test_ralph_hosted_reviews(ck):
    """The two pre-PR reviewers run hosted on glm-5.4, the `glm-5.4` chain is qwen3.8-27b then
    terra, and no `kimi-k3` row survives (ADR 0034; ralph-v2 04 puts both arms' reviewers on
    glm-5.4 and E15 leaves no kimi-k3 anywhere). Read from what fabro reads: the graph's
    stylesheet and workflow.toml."""
    models = stylesheet_models(RAPH)
    for node, cls in (("standards", "review-standards"), ("spec", "review-spec")):
        ck(f"hosted: {node} is the .{cls} stage", "1", count(f'class="{cls}"', RAPH.read_text(), flags="F"))
        ck(f"hosted: .{cls} resolves to glm-5.4", "glm-5.4", models.get(cls, ""))
    fallbacks = tomllib.loads(RALPH_TOML.read_text())["run"]["model"]["fallbacks"]
    ck("hosted: the glm-5.4 chain is qwen3.8-27b then terra",
       "orfallback:qwen3.8-27b|openai:gpt-6.1-terra", "|".join(fallbacks.get("glm-5.4", [])))
    ck("hosted: no kimi-k3 fallback row", "False", str("kimi-k3" in fallbacks))
    ck("hosted: no chain reaches hy4-preview", "",
       " ".join(f"{k}->{'|'.join(v)}" for k, v in fallbacks.items()
                if any("hy4" in t for t in v)))


SETTINGS_EXAMPLE = REPO_ROOT / "ops" / "settings.toml.example"


def overlay_model_ids():
    """Every model id `ops/settings.toml.example` carries: each
    `[llm.providers.<p>.models."<id>"]` table, and each id in a row's `aliases` list. Read as
    text, not through TOML: the example is a comment-heavy document and this must not depend on
    it staying parseable."""
    text = SETTINGS_EXAMPLE.read_text()
    ids = set(re.findall(r'^\[llm\.providers\.[a-z0-9-]+\.models\."([^"]+)"\]$', text, re.M))
    for body in re.findall(r"^aliases = \[(.*?)\]$", text, re.M):
        ids.update(re.findall(r'"([^"]+)"', body))
    return ids


def test_ralph_model_ids_exist_in_the_overlay(ck):
    """Every model id either ralph arm asks for -- a stylesheet class's model, a fallback key,
    or a fallback target -- is a row in `ops/settings.toml.example`.

    2026-12-01..05 (commit 72be5a7): both arms' reviewers moved to `glm-5.4` with no overlay
    row. fabro resolved the unknown id against the default provider, `openai` answered "model
    does not exist", and `[run.model.fallbacks]` handed every hosted review to its first rung
    for four days, with the z.ai coding plan idle and nothing on the run page to show it. The
    graph and the TOML both validate, `preflight` passes, and the stage reports succeeded, so
    this is the only offline check that sees it (invariants-host, *the id the catalog lacks*).
    """
    known = overlay_model_ids()
    asked = set()
    for toml in (RALPH_TOML, WF / "ralph-v2" / "workflow.toml"):
        fallbacks = tomllib.loads(toml.read_text())["run"]["model"]["fallbacks"]
        asked |= set(fallbacks)
        asked |= {t.split(":", 1)[1] for targets in fallbacks.values() for t in targets}
    for graph in (RAPH, RAPH2):
        for model in stylesheet_models(graph).values():
            if re.fullmatch(r"[A-Za-z0-9._-]+", model):
                asked.add(model)
            else:
                # A templated box class, e.g. {{ inputs.coder_pool | default('coders-a') }}:
                # the id fabro resolves is the default, which must be an overlay row too.
                asked |= set(re.findall(r"default\('([^']+)'\)", model))
    ck("overlay: every model id the ralph arms name is an ops/settings.toml.example row",
       "", " ".join(sorted(asked - known)))


def test_ralph_local_review_edges(ck):
    e = edges(RAPH)
    for name, edge in (
        ("lr edges: hygiene enters the prep on the pre-PR route", "hygiene->local_review_prep outcome=succeeded && context.phase=pre"),
        ("lr edges: the prep reviews on go", "local_review_prep->local_standards outcome=succeeded && context.local_review_go=true"),
        ("lr edges: the prep falls back to the Refuter, never a stop", "local_review_prep->refute_prep "),
        ("lr edges: standards then spec, succeeded", "local_standards->local_spec outcome=succeeded"),
        ("lr edges: standards then spec, whatever happened", "local_standards->local_spec "),
        ("lr edges: spec then the gate, succeeded", "local_spec->local_review_gate outcome=succeeded"),
        ("lr edges: spec then the gate, whatever happened", "local_spec->local_review_gate "),
        ("lr edges: Tasks return to pick", "local_review_gate->pick context.local_review_route=tasks"),
        ("lr edges: the gate falls back to the Refuter, never a stop", "local_review_gate->refute_prep "),
    ):
        ck(name, "1", count(edge, e, flags="xF"))
    ck("lr edges: nothing in the local review reaches stop_reason", "0", count("^local_[a-z_]*->stop_reason", e))
    ck("lr edges: nothing in the local review reaches mark_needs_human", "0", count("^local_[a-z_]*->mark", e))
    ck("lr edges: hygiene never reaches the Refuter directly", "0", count("^hygiene->refute_prep", e))


# ---------------------------------------------------------------------------
# The Refuter hold escalation (docs/plans/refuter-escalation, task 03): a Refuter hold with
# findings goes to refute_escalate, gpt-6.1-terra, which may clear a held finding it shows is
# wrong on a checked ground, and a full clear is a pass. The edges (C1), refute_escalate_prep
# (C2), refute_escalate_gate (C4, C5), the package's facts (D3, D4, C6) and one round in node
# order, over RalphRefute's real repository. The branch deletes tests/test_old.py and
# origin/main still has it, so `origin/main:tests/test_old.py:N` is a citation only
# origin/main can satisfy.
# ---------------------------------------------------------------------------
ESV = "ra1esa1esa1esa1esa1esa1esa1esa1esa1es"
ESC_ASSETS = REPO_ROOT / "docs" / "plans" / "refuter-escalation" / "assets"
C_BAD = "The parser rejects a bad token"
D_FIX = {"file": "src/lib.rs", "line": 2, "scenario": "g() returns 1 for every input"}


def esc_criterion(status, criterion, evidence):
    return {"status": status, "criterion": criterion, "evidence": evidence}


def esc_ruling(id_, ruling, ground, evidence):
    return {"id": id_, "ruling": ruling, "ground": ground, "evidence": evidence}


def verdict_of(X):
    return cat(X.T / "review/refute_verdict")


class RalphEscalation(RalphRefute):
    """RalphRefute's repository and nodes, plus the escalation's two command nodes and
    review_gate, staged from ralph's graph."""
    STAGED = RalphRefute.STAGED + ("refute_escalate_prep.sh", "refute_escalate_gate.sh", "review_gate.sh")

    def __init__(self, ck, tmp_path, name):
        super().__init__(ck, tmp_path, name)
        self.eprep = stage_r(ck, "refute_escalate_prep", self.T)
        self.egate = stage_r(ck, "refute_escalate_gate", self.T)
        self.rgate = stage_r(ck, "review_gate", self.T)

    def survivors(self, criteria, defects):
        write(self.T / "review/refute_survivors.json",
              jq_n("{criteria:$c,defects:$d}", "--argjson", "c", json.dumps(criteria), "--argjson", "d", json.dumps(defects)) + "\n")

    def held(self, filt):
        return jq(filt, file=self.T / "review/refute_held.json")

    def esc_result(self, *rulings, visit=ESV, doc=None):
        """A fixture refute_escalation.json, as submit writes it: the rulings and the receipt."""
        body = doc if doc is not None else {"summary": "checked each held item", "rulings": list(rulings)}
        if visit and doc is None:
            body = {"_io": {"visit": visit, "binary": "0.1.0", "stage": "ralph.refute_escalate"}, **body}
        write(self.T / "review/refute_escalation.json", json.dumps(body) + "\n")

    def held_state(self):
        """What refute_gate leaves on a fail hold that did not run out."""
        write(self.T / "review/refute_verdict", "fail\n")
        write(self.T / "review/refute_reason.txt", "The refuter could not confirm the work is done: not_met: the parser rejects a bad token.\n")
        write(self.T / "refute_route", "hold\n")

    def run_prep(self):   # the escalation's prep, not the Refuter's
        return sh(self.eprep, cwd=self.wt, stderr="keep")

    def run_egate(self):
        return sh(self.egate, cwd=self.wt, stderr="keep")

    def checked(self, filt):
        return jq(filt, file=self.T / "review/refute_escalation_checked.json")

    def esc_files(self, label, script=None):
        """The gate's (or another node's) run into label.out/.err/.rc, for routing_check."""
        run_files(["sh", script or self.egate], self.T / label, cwd=self.wt)
        return self.T / label


def test_ralph_escalation_edges(ck):
    e = edges(RAPH)
    for name, edge in (
        ("esc edges: a fail hold escalates", "refute_gate->refute_escalate_prep context.refute_route=hold && context.loop_exhausted=false && context.refute_verdict=fail"),
        ("esc edges: an invalid hold keeps today's edge", "refute_gate->review_prep context.refute_route=hold && context.loop_exhausted=false && context.refute_verdict=invalid"),
        ("esc edges: the judge runs when the prep says so", "refute_escalate_prep->refute_escalate outcome=succeeded && context.refute_escalate=true"),
        ("esc edges: the judge reaches its gate on success", "refute_escalate->refute_escalate_gate outcome=succeeded"),
        ("esc edges: the gate falls back to the reviews, never a stop", "refute_escalate_gate->review_prep "),
    ):
        ck(name, "1", count(edge, e, flags="xF"))
    ck("esc edges: the old hold edge is gone", "0",
       count("^refute_gate->review_prep context.refute_route=hold && context.loop_exhausted=false$", e))
    for node in ("refute_escalate_prep", "refute_escalate", "refute_escalate_gate"):
        ck(f"esc edges: {node} has exactly one unconditional edge", "1", count(f"^{node}->", "\n".join(l for l in e.split("\n") if l.startswith(f"{node}->") and l.endswith(" "))))
    ck("esc edges: nothing in the escalation reaches stop_reason or a mark", "0", count("^refute_escalate[a-z_]*->(stop_reason|mark)", e))
    rg = "\n".join(l for l in e.split("\n") if l.startswith("refute_gate->"))
    ck("esc edges: refute_gate has six exits", "6", count(".", rg))
    ck("esc edges: refute_gate's other edges are as they were", "1|1|1|1", "|".join(count(x, rg, flags="xF") for x in (
        "refute_gate->review_prep context.refute_route=tasks", "refute_gate->review_prep context.refute_route=pass",
        "refute_gate->open_pr context.refute_route=hold && context.loop_exhausted=true", "refute_gate->stop_reason ")))


def test_ralph_escalation_package(ck):
    """D3, D4 and C6 as fabro reads them: the stylesheet, the fallbacks, the matcher, the
    manifest and the assets."""
    text = RAPH.read_text()
    ck("esc package: the judge is the .refute-escalate stage", "1", count('class="refute-escalate"', text, flags="F"))
    ck("esc package: .refute-escalate resolves to gpt-6.1-terra", "gpt-6.1-terra", stylesheet_models(RAPH).get("refute-escalate", ""))
    ck("esc package: reasoning_effort high on the class", "1", count(".refute-escalate  { model: gpt-6.1-terra; reasoning_effort: high; }", text, flags="F"))
    decl = next(l for l in text.split("\n") if l.startswith("    refute_escalate ["))
    for name, needle in (("timeout 20m", 'timeout="20m"'), ("max_retries 1", "max_retries=1"), ("the prompt", 'prompt="@prompts/refute_escalate.md.j2"')):
        ck(f"esc package: the judge declares {name}", "1", count(needle, decl, flags="F"))
    for toml in (RALPH_TOML, WF / "ralph-v2" / "workflow.toml"):
        fallbacks = tomllib.loads(toml.read_text())["run"]["model"]["fallbacks"]
        ck(f"esc package: no fallback row is keyed gpt-6.1-terra ({toml.parent.name})", "False", str("gpt-6.1-terra" in fallbacks))
    guard = tomllib.loads(RALPH_TOML.read_text())["run"]["hooks"]
    matcher = next(h["matcher"] for h in guard if h["id"] == "io-guard")
    ck("esc package: io-guard matches refute_escalate", "1", "1" if re.search(matcher, "refute_escalate") else "0")
    manifest = tomllib.loads(RALPH_TOML.read_text())["run"]["environment"]["env"]["FABRO_IO_MANIFEST"]
    manifest = json.loads(manifest)
    stage = manifest["stages"]["refute_escalate"]
    ck("esc package: the stage is in the generated manifest, hosted", "false", str(stage["box"]).lower())
    ck("esc package: its output and schema", "/tmp/fabro/review/refute_escalation.json|refute_escalation", stage["output"]["path"] + "|" + stage["output"]["schema"]["$id"])
    ck("esc package: its inputs in C3's order", "held|issues|diff|omitted|validation", "|".join(i["name"] for i in stage["inputs"]))
    for path in ("/tmp/fabro/review/refute.json", "/tmp/fabro/review/refute_verdict", "/tmp/fabro/review/refute_reason.txt",
                 "/tmp/fabro/review/refute_survivors.json", "/tmp/fabro/review/refute_dropped.json", "/tmp/fabro/review/refute_history.md",
                 "/tmp/fabro/review/standards.json", "/tmp/fabro/review/spec.json", "/tmp/fabro/review/hygiene_rulings.json"):
        ck(f"esc package: the judge may not read {path.rsplit('/', 1)[1]}", "1", "1" if path in stage["sealed"] else "0")
    for own in ("/tmp/fabro/review/refute_held.json", stage["output"]["path"]):
        ck(f"esc package: the judge's own {own.rsplit('/', 1)[1]} is not Sealed against it", "0", "1" if own in stage["sealed"] else "0")
    for sid, st in manifest["stages"].items():
        if sid != "refute_escalate" and (sid == "refute" or "/tmp/fabro/review/refute.json" in st.get("sealed", [])):
            ck(f"esc package: {sid} seals the three escalation files", "3", "3" if all(p in st["sealed"] for p in (
                "/tmp/fabro/review/refute_held.json", "/tmp/fabro/review/refute_escalation.json", "/tmp/fabro/review/refute_escalation_checked.json")) else "0")
    ck("esc package: the prompt is the asset, byte for byte", "True", str((WF / "ralph/prompts/refute_escalate.md.j2").read_bytes() == (ESC_ASSETS / "refute_escalate.md.j2").read_bytes()))
    ck("esc package: the schema is the asset, byte for byte", "True", str((WF / "_io/schemas/refute_escalation.schema.json").read_bytes() == (ESC_ASSETS / "refute_escalation.schema.json").read_bytes()))
    ck("esc package: the judge's prompt names no /tmp/fabro path", "0", count("/tmp/fabro", file=WF / "ralph/prompts/refute_escalate.md.j2"))


def test_ralph_escalation_prep(ck, tmp_path):
    X = RalphEscalation(ck, tmp_path, "ralph-escalation-prep")
    W = lambda k, r: ctx(lastjson(r.out), k)
    D2 = {"file": "tests/test_old.py", "line": None, "scenario": R_SCN}

    def state(criteria, defects):
        X.fresh()
        write(X.T / "refute_visits", "3\n")
        write(X.T / "review/refute_escalation.json", "{}\n")
        write(X.T / "review/refute_escalation_checked.json", "[]\n")
        X.survivors(criteria, defects)

    # D2: a tampering ruling never escalates, and the three files go first even on a skip.
    state([esc_criterion("not_met", C_BAD, "src/math.py:2 has no check")], [D_FIX])
    write(X.T / "review/hygiene_rulings.json", json.dumps([R_TAMPER]) + "\n")
    r = X.run_prep()
    ck("ep tampering: exit 0", "0", r.rc)
    ck("ep tampering: no escalation", "false", W("refute_escalate", r))
    ck("ep tampering: the reason", "tampering", W("refute_escalate_skip", r))
    ck("ep tampering: one routing object", "1", count("context_updates", r.out))
    ck("ep tampering: the held file is not written", "absent", present(X.T / "review/refute_held.json"))
    ck("ep tampering: the earlier result and checked file are deleted", "absent|absent", present(X.T / "review/refute_escalation.json") + "|" + present(X.T / "review/refute_escalation_checked.json"))
    ck("ep tampering: the note", "1", count("escalation skipped: tampering", r.err))
    ck("ep tampering: no brace on stderr", "0", count("[{}]", r.err))

    state([esc_criterion("not_met", C_BAD, "src/math.py:2 has no check")], [])
    rm(X.T / "review/refute_survivors.json")
    r = X.run_prep()
    ck("ep no survivors file: exit 0", "0", r.rc)
    ck("ep no survivors file: no_survivors", "no_survivors", W("refute_escalate_skip", r))
    ck("ep no survivors file: no escalation", "false", W("refute_escalate", r))
    write(X.T / "review/refute_survivors.json", "[1, 2]\n"); r = X.run_prep()
    ck("ep survivors not an object: no_survivors", "no_survivors", W("refute_escalate_skip", r))
    write(X.T / "review/refute_survivors.json", "{not json"); r = X.run_prep()
    ck("ep survivors unreadable: no_survivors and exit 0", "no_survivors|0", W("refute_escalate_skip", r) + "|" + str(r.rc))

    state([esc_criterion("met", C_BAD, "src/math.py:2")], []); r = X.run_prep()
    ck("ep all met: nothing_held", "nothing_held", W("refute_escalate_skip", r))
    ck("ep all met: no escalation", "false", W("refute_escalate", r))

    state([esc_criterion("met", "the suite passes", "src/math.py:1"),
           esc_criterion("not_met", C_BAD, "src/math.py:2 has no check"),
           esc_criterion("unverifiable", "The screen looks right", "needs a browser")], [D_FIX, D2])
    r = X.run_prep()
    ck("ep go: exit 0", "0", r.rc)
    ck("ep go: escalates", "true", W("refute_escalate", r))
    ck("ep go: no skip reason", "", W("refute_escalate_skip", r))
    ck("ep go: one routing object", "1", count("context_updates", r.out))
    ck("ep go: round from refute_visits", "3", X.held(".round"))
    ck("ep go: held criteria in file order, met left out", '["c1","c2"]', X.held("[.criteria[].id] | tojson"))
    ck("ep go: c1 is the not_met with its text", "not_met|" + C_BAD + "|src/math.py:2 has no check", X.held('.criteria[0] | [.status, .criterion, .evidence] | join("|")'))
    ck("ep go: c2 is the unverifiable", "unverifiable|The screen looks right|needs a browser", X.held('.criteria[1] | [.status, .criterion, .evidence] | join("|")'))
    ck("ep go: every defect in file order, numbered d1..", "d1|d2", X.held('[.defects[].id] | join("|")'))
    ck("ep go: a defect keeps its line", "src/lib.rs|2", X.held('.defects[0] | [.file, (.line | tostring)] | join("|")'))
    ck("ep go: a line of null stays null", "null", X.held(".defects[1].line"))
    ck("ep go: the earlier result and checked file are deleted", "absent|absent", present(X.T / "review/refute_escalation.json") + "|" + present(X.T / "review/refute_escalation_checked.json"))
    ck("ep go: the note", "1", count("escalation: round 3, 2 held criterion(s) and 2 defect(s)", r.err))
    ck("ep go: the routing contract", "true", routing_check(ck, "ep go", X.esc_files("epgo", X.eprep), ".context_updates.refute_escalate"))
    write(X.T / "review/hygiene_rulings.json", json.dumps([R_TAMPER]) + "\n")
    ck("ep skip: a skip keeps the contract too", "false", routing_check(ck, "ep skip", X.esc_files("epskip", X.eprep), ".context_updates.refute_escalate"))
    rm(X.T / "review/hygiene_rulings.json"); X.run_prep()
    write(X.T / "refute_visits", "garbage\n"); X.run_prep()
    ck("ep go: a bad visit counter reads 0", "0", X.held(".round"))
    rm(X.T / "refute_visits"); X.run_prep()
    ck("ep go: no visit counter reads 0", "0", X.held(".round"))
    write(X.T / "refute_visits", "3\n")
    # A defect alone escalates (D1), and so does an unverifiable-only hold.
    X.survivors([esc_criterion("met", "the suite passes", "src/math.py:1")], [D_FIX]); r = X.run_prep()
    ck("ep defect only: escalates with no criterion", "true|0|1", W("refute_escalate", r) + "|" + X.held(".criteria | length") + "|" + X.held(".defects | length"))
    X.survivors([esc_criterion("unverifiable", "The screen looks right", "needs a browser")], []); r = X.run_prep()
    ck("ep unverifiable only: escalates", "true", W("refute_escalate", r))
    ck("ep unverifiable only: holds that criterion", "c1|unverifiable", X.held('[.criteria[] | .id + "|" + .status] | join(",")'))


def test_ralph_escalation_gate_clears(ck, tmp_path):
    X = RalphEscalation(ck, tmp_path, "ralph-escalation-clears")
    W = lambda k, r: ctx(lastjson(r.out), k)
    verdict = lambda: cat(X.T / "review/refute_verdict")
    route = lambda: cat(X.T / "refute_route")

    def setup(*rulings, **kw):
        X.fresh()
        mkreadok(X.T, ESV)
        write(X.T / "refute_visits", "3\n")
        X.survivors([esc_criterion("not_met", C_BAD, "src/math.py:2 has no check"),
                     esc_criterion("unverifiable", "grep -c def tests/test_math.py prints 1", "ci.sh does not run it"),
                     esc_criterion("unverifiable", "git ls-files tests/test_old.py prints nothing", "unverifiable"),
                     esc_criterion("not_met", "the old tests are ported", "the parser error path has no test")],
                    [D_FIX, {"file": "tests/test_old.py", "line": None, "scenario": R_SCN}])
        X.prep = X.run_prep()
        X.held_state()
        X.esc_result(*rulings, **kw)

    # Clears that hold, one per ground and per form (C4).
    setup(esc_ruling("c1", "clear", "met", "src/math.py:2 rejects the bad token"),
          esc_ruling("c2", "clear", "met", "`grep -c def tests/test_math.py` prints 1"),
          esc_ruling("c3", "clear", "met", "`git ls-files tests/test_old.py` prints nothing"),
          esc_ruling("c4", "clear", "pre_existing", "the same gap is on origin/main: origin/main:tests/test_old.py:2 has no such test"),
          esc_ruling("d1", "clear", "wrong", "src/lib.rs:2 handles that input"),
          esc_ruling("d2", "clear", "wrong", "src/lib.rs:1"))
    r = X.run_egate()
    ck("eg cleared: exit 0", "0", r.rc)
    ck("eg cleared: outcome", "cleared", W("refute_escalation", r))
    ck("eg cleared: counts", "6|0", W("refute_escalation_cleared", r) + "|" + W("refute_escalation_upheld", r))
    ck("eg cleared: route key", "pass", W("refute_route", r))
    ck("eg cleared: the four keys, and only them", "refute_escalation,refute_escalation_cleared,refute_escalation_upheld,refute_route", jq('.context_updates | keys | join(",")', lastjson(r.out)))
    ck("eg cleared: the verdict file is pass", "pass", verdict())
    ck("eg cleared: the reason is deleted", "absent", present(X.T / "review/refute_reason.txt"))
    ck("eg cleared: the route file is pass", "pass", route())
    ck("eg cleared: the checked file, one entry per held item in held order", '["c1","c2","c3","c4","d1","d2"]', X.checked("[.[].id] | tojson"))
    ck("eg cleared: kinds from the ids", '["criterion","criterion","criterion","criterion","defect","defect"]', X.checked("[.[].kind] | tojson"))
    ck("eg cleared: statuses are the Refuter's", '["not_met","unverifiable","unverifiable","not_met","defect","defect"]', X.checked("[.[].status] | tojson"))
    ck("eg cleared: rulings and checks", '["clear","clear","clear","clear","clear","clear"]|["ok","ok","ok","ok","ok","ok"]', X.checked("[.[].ruling] | tojson") + "|" + X.checked("[.[].check] | tojson"))
    ck("eg cleared: grounds and evidence kept", '["met","met","met","pre_existing","wrong","wrong"]', X.checked("[.[].ground] | tojson"))
    ck("eg cleared: a criterion's text", C_BAD, X.checked(".[0].text"))
    ck("eg cleared: a defect's text with its line", "src/lib.rs:2: g() returns 1 for every input", X.checked(".[4].text"))
    ck("eg cleared: a defect with no line keeps the file and the scenario", "tests/test_old.py: " + R_SCN, X.checked(".[5].text"))
    ck("eg cleared: the note", "1", count("escalation gate: cleared, 6 cleared and 0 upheld", r.err))
    ck("eg cleared: the routing contract", "pass", routing_check(ck, "eg cleared", X.esc_files("egcleared"), ".context_updates.refute_route"))
    ck("eg cleared: nothing stray in the checkout", "0", count("^refute_", run(["git", "-C", str(X.wt), "status", "--porcelain"]).out))


def test_ralph_escalation_gate_failed_clears(ck, tmp_path):
    X = RalphEscalation(ck, tmp_path, "ralph-escalation-failed-clears")
    W = lambda k, r: ctx(lastjson(r.out), k)

    def setup(rulings):
        X.fresh()
        mkreadok(X.T, ESV)
        X.survivors([esc_criterion("not_met", C_BAD, "src/math.py:2 has no check")], [D_FIX])
        X.run_prep()
        X.held_state()
        X.esc_result(*rulings)

    # Each clear fails its check and becomes an uphold with the reason (C4).
    for label, ruling, other, check in (
        ("a path that does not exist", esc_ruling("c1", "clear", "met", "src/gone.py:12 shows the raise"), [], "src/gone.py is not a file in the checkout"),
        ("a line past the file's end", esc_ruling("c1", "clear", "met", "src/math.py:99 shows the raise"), [], "src/math.py has no line 99"),
        ("line zero", esc_ruling("c1", "clear", "met", "src/math.py:0"), [], "src/math.py has no line 0"),
        ("a path with ..", esc_ruling("c1", "clear", "met", "../tests/test_math.py:1"), [], "../tests/test_math.py may not contain .."),
        ("no path and no command", esc_ruling("c1", "clear", "met", "the code plainly rejects it"), [], "no path:N in the evidence"),
        ("a backticked command outside the read-only set", esc_ruling("c1", "clear", "met", "`rm -rf src` cleans it up"), [], "no path:N in the evidence"),
        ("a backticked git show is not in the set", esc_ruling("c1", "clear", "met", "`git show HEAD:src/math.py` has it"), [], "no path:N in the evidence"),
        ("a word that only starts like grep", esc_ruling("c1", "clear", "met", "`grepping src/math.py` finds it"), [], "no path:N in the evidence"),
        ("met on a defect", esc_ruling("d1", "clear", "met", "src/lib.rs:2"), [esc_ruling("c1", "uphold", "none", "it stands")], "met clears a criterion only"),
        ("wrong on a criterion", esc_ruling("c1", "clear", "wrong", "src/math.py:2"), [], "wrong clears a defect only"),
        ("a clear with ground none", esc_ruling("c1", "clear", "none", "src/math.py:2"), [], "a clear needs a ground other than none"),
        ("pre_existing with no origin/main citation", esc_ruling("c1", "clear", "pre_existing", "src/math.py:2"), [], "no origin/main path:N in the evidence"),
        ("pre_existing on a path origin/main lacks", esc_ruling("c1", "clear", "pre_existing", "origin/main:src/gone.py:3"), [], "origin/main:src/gone.py is not a file"),
        ("pre_existing on a directory", esc_ruling("c1", "clear", "pre_existing", "origin/main:src:1"), [], "origin/main:src is not a file"),
        ("pre_existing past the end", esc_ruling("c1", "clear", "pre_existing", "origin/main:src/math.py:99"), [], "origin/main:src/math.py has no line 99"),
        ("pre_existing with ..", esc_ruling("c1", "clear", "pre_existing", "origin/main:../x:1"), [], "../x may not contain .."),
    ):
        setup([ruling] + other)
        r = X.run_egate()
        ck(f"egf ({label}): exit 0", "0", r.rc)
        ck(f"egf ({label}): outcome upheld", "upheld", W("refute_escalation", r))
        ck(f"egf ({label}): nothing cleared", "0", W("refute_escalation_cleared", r))
        ck(f"egf ({label}): the clear is an uphold with the reason", f"uphold|{check}", X.checked(f'.[] | select(.id == "{ruling["id"]}") | [.ruling, .check] | join("|")'))
        ck(f"egf ({label}): the ground and evidence are kept for the report", f'{ruling["ground"]}|{ruling["evidence"]}', X.checked(f'.[] | select(.id == "{ruling["id"]}") | [.ground, .evidence] | join("|")'))
        ck(f"egf ({label}): verdict and route stay", "fail|hold", verdict_of(X) + "|" + cat(X.T / "refute_route"))
        ck(f"egf ({label}): the reason is untouched", "1", "1" if cat(X.T / "review/refute_reason.txt").startswith("The refuter could not confirm the work is done: not_met: the parser rejects a bad token.") else "0")
        ck(f"egf ({label}): one entry per held item", "2", X.checked("length"))

    # A clear beside a good path holds, whatever else the evidence says.
    setup([esc_ruling("c1", "clear", "met", "src/math.py:2 has it, though `rm -rf src` was suggested")])
    X.run_egate()
    ck("egf: a good path:N holds", "clear|ok", X.checked('.[0] | [.ruling, .check] | join("|")'))
    setup([esc_ruling("c1", "clear", "met", "`grep -c def tests/test_math.py` prints 1, and src/gone.py:3 is gone")])
    X.run_egate()
    ck("egf: a read-only command holds when the path token does not", "clear|ok", X.checked('.[0] | [.ruling, .check] | join("|")'))
    for cmd in ("wc -l src/math.py", "test -f src/math.py", "git grep def src"):
        setup([esc_ruling("c1", "clear", "met", f"`{cmd}` answers it")])
        X.run_egate()
        ck(f"egf: {cmd.split()[0]} or its pair is in the read-only set", "clear|ok", X.checked('.[0] | [.ruling, .check] | join("|")'))



def test_ralph_escalation_gate_never_runs_the_evidence(ck, tmp_path):
    X = RalphEscalation(ck, tmp_path, "ralph-escalation-never-run")
    X.fresh()
    mkreadok(X.T, ESV)
    X.survivors([esc_criterion("not_met", C_BAD, "src/math.py:2 has no check")], [])
    X.run_prep()
    X.held_state()
    for label, evidence, clears in (
        ("a backticked touch", "`touch escalation-ran.txt` proves it", "uphold"),
        ("a backticked touch beside a good path", "src/math.py:2 has it, and `touch escalation-ran.txt` proves it", "clear"),
        ("a command substitution", "$(touch escalation-ran.txt) src/math.py:2", "clear"),
        ("a backticked shell", "`sh -c 'touch escalation-ran.txt'`", "uphold"),
    ):
        rm(X.wt / "escalation-ran.txt")
        X.esc_result(esc_ruling("c1", "clear", "met", evidence))
        r = X.run_egate()
        ck(f"egn ({label}): exit 0", "0", r.rc)
        ck(f"egn ({label}): the command was not run", "absent", present(X.wt / "escalation-ran.txt"))
        ck(f"egn ({label}): the ruling is as the path says", clears, X.checked(".[0].ruling"))


def test_ralph_escalation_gate_outcomes(ck, tmp_path):
    X = RalphEscalation(ck, tmp_path, "ralph-escalation-outcomes")
    W = lambda k, r: ctx(lastjson(r.out), k)
    verdict = lambda: cat(X.T / "review/refute_verdict")
    route = lambda: cat(X.T / "refute_route")
    reason = lambda: cat(X.T / "review/refute_reason.txt")

    def setup(*rulings, visit=ESV, doc=None):
        X.fresh()
        mkreadok(X.T, ESV)
        write(X.T / "refute_visits", "3\n")
        X.survivors([esc_criterion("not_met", C_BAD, "src/math.py:2 has no check"),
                     esc_criterion("unverifiable", "The screen looks right", "needs a browser"),
                     esc_criterion("not_met", "grep -c def tests/test_math.py prints 1", "ci.sh does not run it"),
                     esc_criterion("unverifiable", "git ls-files tests/test_old.py prints nothing", "unverifiable")],
                    [D_FIX, {"file": "tests/test_old.py", "line": None, "scenario": R_SCN}])
        X.run_prep()
        X.held_state()
        X.esc_result(*rulings, visit=visit, doc=doc)

    UP = lambda i, e="": esc_ruling(i, "uphold", "none", e)

    # partial: two clear, four stand; the reason lists only what stands.
    setup(esc_ruling("c1", "clear", "met", "src/math.py:2"), esc_ruling("c3", "clear", "met", "`grep -c def tests/test_math.py` prints 1"),
          UP("c2", "it is a UI criterion"), UP("c4"), UP("d1", "the function is wrong"), UP("d2", ""))
    r = X.run_egate()
    ck("ego partial: exit 0", "0", r.rc)
    ck("ego partial: outcome", "partial", W("refute_escalation", r))
    ck("ego partial: counts", "2|4", W("refute_escalation_cleared", r) + "|" + W("refute_escalation_upheld", r))
    ck("ego partial: route key", "hold", W("refute_route", r))
    ck("ego partial: verdict stays fail", "fail", verdict())
    ck("ego partial: route file stays hold", "hold", route())
    ck("ego partial: the reason keeps its opening words", "1", "1" if reason().startswith("The refuter could not confirm the work is done: ") else "0")
    ck("ego partial: the reason names only the upheld, in refute_gate's format, with the count",
       "The refuter could not confirm the work is done: unverifiable: The screen looks right; unverifiable: git ls-files tests/test_old.py prints nothing; defect at src/lib.rs:2: g() returns 1 for every input; defect at tests/test_old.py: " + R_SCN + " (2 cleared on escalation).",
       reason())
    ck("ego partial: four upheld entries, each with check ok", '["ok","ok","ok","ok"]', X.checked('[.[] | select(.ruling == "uphold") | .check] | tojson'))
    ck("ego partial: the routing contract", "hold", routing_check(ck, "ego partial", X.esc_files("egopartial"), ".context_updates.refute_route"))
    # Five items at most, as refute_gate writes them.
    X.survivors([esc_criterion("not_met", f"criterion {i}", "x") for i in range(1, 8)], []); X.run_prep(); X.held_state()
    X.esc_result(esc_ruling("c1", "clear", "met", "src/math.py:2"), *[UP(f"c{i}") for i in range(2, 8)])
    X.run_egate()
    ck("ego partial cap: five items", "The refuter could not confirm the work is done: not_met: criterion 2; not_met: criterion 3; not_met: criterion 4; not_met: criterion 5; not_met: criterion 6 (1 cleared on escalation).", reason())

    # upheld: nothing clears; nothing beyond the checked file.
    setup(*[UP(i, "it stands") for i in ("c1", "c2", "c3", "c4", "d1", "d2")])
    r = X.run_egate()
    ck("ego upheld: exit 0", "0", r.rc)
    ck("ego upheld: outcome", "upheld", W("refute_escalation", r))
    ck("ego upheld: counts", "0|6", W("refute_escalation_cleared", r) + "|" + W("refute_escalation_upheld", r))
    ck("ego upheld: nothing beyond the checked file", "fail|hold|The refuter could not confirm the work is done: not_met: the parser rejects a bad token.", "|".join((verdict(), route(), reason())))
    ck("ego upheld: the upheld evidence is kept", "it stands", X.checked(".[0].evidence"))

    # Two different rulings for one id, and a held id with no ruling: both upheld.
    X.survivors([esc_criterion("not_met", "one", "x"), esc_criterion("not_met", "two", "y"), esc_criterion("not_met", "three", "z")], [])
    X.run_prep(); X.held_state()
    X.esc_result(esc_ruling("c1", "clear", "met", "src/math.py:1"), esc_ruling("c1", "clear", "met", "src/math.py:2"),
                 esc_ruling("c3", "clear", "met", "src/math.py:2"), esc_ruling("c3", "clear", "met", "src/math.py:2"),
                 esc_ruling("c9", "clear", "met", "src/math.py:2"), esc_ruling("x{1}", "clear", "met", "src/math.py:2"))
    r = X.run_egate()
    ck("ego rulings: exit 0", "0", r.rc)
    ck("ego rulings: outcome partial", "partial", W("refute_escalation", r))
    ck("ego rulings: two rulings for one id are no single ruling", "uphold|no single ruling", X.checked('.[] | select(.id == "c1") | [.ruling, .check] | join("|")'))
    ck("ego rulings: a held id with no ruling is upheld", "uphold|no single ruling", X.checked('.[] | select(.id == "c2") | [.ruling, .check] | join("|")'))
    ck("ego rulings: the identical pair is one clear", "clear|ok", X.checked('.[] | select(.id == "c3") | [.ruling, .check] | join("|")'))
    ck("ego rulings: counts", "1|2", W("refute_escalation_cleared", r) + "|" + W("refute_escalation_upheld", r))
    ck("ego rulings: an unknown id is ignored", "3", X.checked("length"))
    ck("ego rulings: one stderr line per unknown id, printably", "2", count("escalation gate: ignored a ruling on ", r.err))
    ck("ego rulings: the odd id is not printed raw", "0", count("x{1}", r.err))
    ck("ego rulings: no brace on stderr", "0", count("[{}]", r.err))

    # invalid: a receipt with the wrong visit. Everything is upheld, nothing else moves.
    setup(*[esc_ruling(i, "clear", "met", "src/math.py:2") for i in ("c1", "c2", "c3", "c4", "d1", "d2")], visit="nowhere")
    r = X.run_egate()
    ck("ego invalid: exit 0", "0", r.rc)
    ck("ego invalid: outcome", "invalid", W("refute_escalation", r))
    ck("ego invalid: counts", "0|6", W("refute_escalation_cleared", r) + "|" + W("refute_escalation_upheld", r))
    ck("ego invalid: every item upheld with the check", '["uphold","uphold","uphold","uphold","uphold","uphold"]|["no valid escalation result","no valid escalation result","no valid escalation result","no valid escalation result","no valid escalation result","no valid escalation result"]', X.checked("[.[].ruling] | tojson") + "|" + X.checked("[.[].check] | tojson"))
    ck("ego invalid: the held items are still listed", '["c1","c2","c3","c4","d1","d2"]', X.checked("[.[].id] | tojson"))
    ck("ego invalid: verdict and reason untouched", "fail|The refuter could not confirm the work is done: not_met: the parser rejects a bad token.", "|".join((verdict(), reason())))
    ck("ego invalid: route file and key hold", "hold|hold", route() + "|" + W("refute_route", r))
    ck("ego invalid: the note", "1", count("escalation gate: invalid, 0 cleared and 6 upheld", r.err))
    for label, kw in (
        ("no stage.json", None), ("rulings not a list", {"doc": {"summary": "s", "rulings": "c1 clear", "_io": {"visit": ESV}}}),
        ("a malformed result", {"doc": "{not json"}), ("a result without a receipt", {"doc": {"summary": "s", "rulings": [esc_ruling("c1", "clear", "met", "src/math.py:2")]}}),
    ):
        setup(*[esc_ruling(i, "clear", "met", "src/math.py:2") for i in ("c1", "c2", "c3", "c4", "d1", "d2")])
        if label == "no stage.json":
            rm(X.T / ".io/stage.json")
            X.esc_result(*[esc_ruling(i, "clear", "met", "src/math.py:2") for i in ("c1", "c2", "c3", "c4", "d1", "d2")])
        elif kw is not None:
            X.esc_result(visit=None, **kw)
        r = X.run_egate()
        ck(f"ego invalid ({label}): exit 0 and invalid", "0|invalid", f"{r.rc}|{W('refute_escalation', r)}")
        ck(f"ego invalid ({label}): everything upheld", "0|6", W("refute_escalation_cleared", r) + "|" + W("refute_escalation_upheld", r))
    setup(); rm(X.T / "review/refute_escalation.json")
    r = X.run_egate()
    ck("ego invalid (no result): invalid", "invalid", W("refute_escalation", r))
    write(X.T / "review/refute_held.json", "{broken\n")
    r = X.run_egate()
    ck("ego invalid (a malformed held list): invalid and an empty checked file", "invalid|[]", W("refute_escalation", r) + "|" + X.checked("tojson"))
    rm(X.T / "review/refute_held.json")
    r = X.run_egate()
    ck("ego invalid (no held list): invalid and an empty checked file", "invalid|[]", W("refute_escalation", r) + "|" + X.checked("tojson"))
    X.esc_result(esc_ruling("c1", "clear", "met", "src/math.py:2"))
    write(X.T / "review/refute_held.json", '{"criteria": [], "defects": []}\n')
    r = X.run_egate()
    ck("ego empty held list: never cleared", "upheld|0|0|hold", "|".join((W("refute_escalation", r), W("refute_escalation_cleared", r), W("refute_escalation_upheld", r), W("refute_route", r))))


def test_ralph_escalation_round(ck, tmp_path):
    """One round in node order: refute_gate holds on round 3, the prep escalates, a fixture
    escalation clears everything, the gate lifts the hold, and review_gate then routes as it
    does after a Refuter pass on round 3: one blocking review error buys the extra pass."""
    X = RalphEscalation(ck, tmp_path, "ralph-escalation-round")
    W = lambda k, r: ctx(lastjson(r.out), k)
    X.fresh()
    r = X.chain([R_REQ, R_RS], visits="3", criteria=[{"criterion": C_BAD, "status": "not_met", "evidence": "src/math.py:2 has no check"}])
    ck("round: the Refuter holds on round 3", "hold|fail", W("refute_route", r) + "|" + W("refute_verdict", r))
    ck("round: the loop has not run out", "false", W("loop_exhausted", r))
    ck("round: the reason is the Refuter's", "The refuter could not confirm the work is done: not_met: " + C_BAD + ".", cat(X.T / "review/refute_reason.txt"))
    ck("round: no Task", "0", X.tasks("length"))
    mkreadok(X.T, ESV)
    r = X.run_prep()
    ck("round: the prep escalates the round-3 hold", "true|3", W("refute_escalate", r) + "|" + X.held(".round"))
    ck("round: one held criterion, no defect", "1|0", X.held(".criteria | length") + "|" + X.held(".defects | length"))
    X.esc_result(esc_ruling("c1", "clear", "met", "src/math.py:2 rejects the bad token"))
    r = X.run_egate()
    ck("round: the gate clears it", "cleared|1|0", "|".join(W(k, r) for k in ("refute_escalation", "refute_escalation_cleared", "refute_escalation_upheld")))
    ck("round: verdict, reason and route are a Refuter pass", "pass|absent|pass", "|".join((cat(X.T / "review/refute_verdict"), present(X.T / "review/refute_reason.txt"), cat(X.T / "refute_route"))))
    # The reviews: one standards error on round 3 is the one extra review pass (2026-11-02).
    std = jq_n('{decision:"findings",summary:"one",findings:[{id:"STD-001",severity:"error",message:"the retry never happens",files:["src/math.py"],line:1,suggestion:"do it"}]}')
    spec = '{"decision":"approve","summary":"clean","findings":[],"risk":2}'
    write(X.T / "review/standards.json", jq('._io={stage:"standards",visit:"v1"}', std, raw=False) + "\n")
    write(X.T / "review/spec.json", jq('._io={stage:"spec",visit:"v2"}', spec, raw=False) + "\n")
    r = sh(X.rgate, cwd=X.wt, stderr="keep")
    j = lastjson(r.out)
    ck("round: review_gate exit 0", "0", r.rc)
    ck("round: the extra pass", "tasks", ctx(j, "review_route"))
    ck("round: its id is rvx", "rvxs1", jq(".[0].id", file=X.T / "tasks.json"))
    ck("round: pending", "pending", cat(X.T / "review_extra"))
    ck("round: the checked file survives for the report", "1", X.checked('[.[] | select(.id == "c1" and .ruling == "clear")] | length | tostring'))
