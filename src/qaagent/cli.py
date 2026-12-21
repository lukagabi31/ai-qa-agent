"""Command line: ``qa-agent demo | explore | demo-site | bugs | verify-repros``."""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

from . import __version__
from .agent import AgentConfig, QAAgent, RunResult
from .demo.server import serve
from .drivers import DriverError, get_driver
from .llm import LLMError, get_llm
from .report import write_all
from .repro import run_pytest, write_repros
from .scoring import load_bugs, score


def _log(quiet: bool):
    return (lambda _m: None) if quiet else (lambda m: print(m, file=sys.stderr))


def _config(args: argparse.Namespace, evidence: Path | None) -> AgentConfig:
    llm = get_llm(args.llm) if args.llm else None
    return AgentConfig(
        max_pages=args.max_pages,
        max_cases=args.max_cases,
        slow_ms=args.slow_ms,
        read_only=getattr(args, "read_only", False),
        delay_s=getattr(args, "delay", 0.0),
        llm=llm,
        evidence_dir=evidence,
    )


def _explore(url: str, args: argparse.Namespace, evidence: Path | None) -> RunResult:
    driver = get_driver(args.driver, headless=not getattr(args, "headed", False))
    try:
        return QAAgent(driver, _config(args, evidence), _log(args.quiet)).run(url)
    finally:
        driver.close()


def _print_summary(run: RunResult) -> None:
    s = run.summary()
    sev = s["by_severity"]
    print(
        f"{s['driver']:<8} pages {s['pages']:>3}  form tests {s['cases_run']:>3}  bugs {s['findings']:>3}  "
        f"(critical {sev['critical']}, high {sev['high']}, medium {sev['medium']}, low {sev['low']})  {s['seconds']} s"
    )
    for f in run.findings:
        print(f"  {f.id}  {f.severity:<8} {f.title}")


# --------------------------------------------------------------------------- commands


def cmd_demo(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if out.exists() and args.clean:
        shutil.rmtree(out)
    bugs = load_bugs()
    buggy_srv, buggy_url = serve(fixed=False)
    fixed_srv, fixed_url = serve(fixed=True)
    try:
        print(f"buggy build {buggy_url} · fixed build {fixed_url}", file=sys.stderr)
        run = _explore(buggy_url + "/", args, out / "evidence")
        fixed = _explore(fixed_url + "/", args, None)
    finally:
        buggy_srv.shutdown()
        fixed_srv.shutdown()
    browser = run.driver == "browser"
    sc = score(run.findings, bugs, browser=browser, llm=run.llm != "none", fixed_findings=fixed.findings)
    write_all(run, out, project_key=args.project_key, score=sc, bugs=bugs, fixed=fixed)
    if args.repro:
        names = write_repros(run.findings, run.start_url, out / "repro", args.slow_ms)
        print(f"wrote {len(names)} regression tests to {out / 'repro'}", file=sys.stderr)
    _print_summary(run)
    print(
        f"\nrecall {sc.recall_in_scope:.0%} of the {len(sc.in_scope)} bugs this setup can detect "
        f"({sc.recall_all:.0%} of all {len(bugs)}) · precision {sc.precision:.0%} · "
        f"{len(sc.fixed_site_findings)} reports on the fixed build"
    )
    missed = [b for b in sc.in_scope if not sc.found.get(b)]
    if missed:
        print("missed: " + ", ".join(missed))
    print(f"report: {out / 'report.md'}")
    ok = True
    if args.min_recall is not None and sc.recall_in_scope < args.min_recall:
        print(f"GATE FAILED: recall {sc.recall_in_scope:.0%} < {args.min_recall:.0%}")
        ok = False
    if args.max_false_positives is not None:
        fp = len(sc.fixed_site_findings) + len(sc.false_positives)
        if fp > args.max_false_positives:
            print(f"GATE FAILED: {fp} false positives > {args.max_false_positives}")
            ok = False
    return 0 if ok else 1


def cmd_explore(args: argparse.Namespace) -> int:
    print(
        "Only test websites you own or are allowed to test. The agent submits forms; use --read-only on sites "
        "where a form submission could have real effects.",
        file=sys.stderr,
    )
    out = Path(args.out)
    run = _explore(args.url, args, out / "evidence")
    sc = bugs = None
    if args.ground_truth:
        bugs = load_bugs(args.ground_truth)
        sc = score(run.findings, bugs, browser=run.driver == "browser", llm=run.llm != "none")
    write_all(run, out, project_key=args.project_key, score=sc, bugs=bugs)
    if args.repro:
        write_repros(run.findings, run.start_url.rstrip("/"), out / "repro", args.slow_ms)
    _print_summary(run)
    print(f"report: {out / 'report.md'}")
    if args.fail_on:
        order = ["low", "medium", "high", "critical"]
        worst = [f for f in run.findings if order.index(f.severity) >= order.index(args.fail_on)]
        if worst:
            print(f"GATE FAILED: {len(worst)} bug(s) at or above {args.fail_on}")
            return 1
    return 0


def cmd_site(args: argparse.Namespace) -> int:
    server, url = serve(fixed=args.fixed, port=args.port)
    print(f"{'fixed' if args.fixed else 'buggy'} demo bookshop running at {url}  (Ctrl+C to stop)", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.shutdown()
    return 0


def cmd_bugs(args: argparse.Namespace) -> int:
    for b in load_bugs(args.file):
        needs = f" [needs {b.needs}]" if b.needs else ""
        print(f"{b.id}  {', '.join(b.detectors):<38} {b.title}{needs}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    folder = Path(args.folder)
    if not (folder / "test_regressions.py").exists():
        print(f"no generated tests in {folder}; run `qa-agent demo --driver browser --repro` first")
        return 2
    buggy_srv, buggy_url = serve(fixed=False)
    fixed_srv, fixed_url = serve(fixed=True)
    try:
        on_buggy = run_pytest(folder, buggy_url)
        on_fixed = run_pytest(folder, fixed_url)
    finally:
        buggy_srv.shutdown()
        fixed_srv.shutdown()
    total = len(on_buggy.passed) + len(on_buggy.failed)
    print(f"buggy build: {len(on_buggy.failed)}/{total} tests fail (expected: all)")
    print(f"fixed build: {len(on_fixed.passed)}/{total} tests pass (expected: all)")
    for name in on_buggy.passed:
        print(f"  passes on the buggy build (does not reproduce): {name}")
    for name in on_fixed.failed:
        print(f"  fails on the fixed build (flaky or false positive): {name}")
    return 0 if total and not on_buggy.passed and not on_fixed.failed else 1


# --------------------------------------------------------------------------- parser


def _agent_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--driver", default="browser", help="browser (Playwright Chromium, default), firefox, webkit or http"
    )
    p.add_argument(
        "--llm",
        help="add the LLM planner, judge and cross-page review, e.g. openai:gpt-4o-mini, "
        "anthropic:claude-haiku-4-5, gemini:gemini-2.5-flash, ollama:llama3.1",
    )
    p.add_argument("--max-pages", type=int, default=40)
    p.add_argument("--max-cases", type=int, default=200, help="maximum number of form submissions")
    p.add_argument("--slow-ms", type=float, default=2000.0, help="page load time that counts as slow")
    p.add_argument("--out", default="reports/latest")
    p.add_argument("--project-key", default="QA", help="Jira project key used in jira_issues.json")
    p.add_argument("--repro", action="store_true", help="also write Playwright regression tests to OUT/repro")
    p.add_argument("--headed", action="store_true", help="show the browser window")
    p.add_argument("--quiet", "-q", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qa-agent", description="Exploratory QA agent for websites.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo", help="run the agent on the bundled bookshop (buggy and fixed builds) and score it")
    _agent_args(d)
    d.add_argument("--clean", action="store_true", help="delete OUT before writing")
    d.add_argument("--min-recall", type=float, help="exit 1 if recall on detectable bugs is below this (0-1)")
    d.add_argument("--max-false-positives", type=int, help="exit 1 above this many false positives")
    d.set_defaults(func=cmd_demo)

    e = sub.add_parser("explore", help="explore any website you are allowed to test")
    e.add_argument("url")
    _agent_args(e)
    e.add_argument("--read-only", action="store_true", help="do not submit POST forms")
    e.add_argument("--delay", type=float, default=0.0, help="seconds to wait between requests")
    e.add_argument("--ground-truth", help="YAML list of known bugs to score against")
    e.add_argument("--fail-on", choices=["low", "medium", "high", "critical"], help="exit 1 on bugs at this level")
    e.set_defaults(func=cmd_explore)

    s = sub.add_parser("demo-site", help="serve the demo bookshop")
    s.add_argument("--fixed", action="store_true", help="serve the build with every seeded bug fixed")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(func=cmd_site)

    b = sub.add_parser("bugs", help="list the seeded bugs of the demo site")
    b.add_argument("--file", help="another ground-truth YAML")
    b.set_defaults(func=cmd_bugs)

    v = sub.add_parser("verify-repros", help="check generated regression tests: fail on buggy, pass on fixed")
    v.add_argument("folder", nargs="?", default="reports/latest/repro")
    v.set_defaults(func=cmd_verify)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (DriverError, LLMError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
