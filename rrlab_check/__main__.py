"""Command line entry point for fetch, build, compare, report, all, agent, enrich and site."""
import argparse

from . import config, database, enrich, fetch, match, report, site


def cmd_fetch(args):
    """Run the download command."""
    fetch.fetch(refresh=args.refresh)


def cmd_build(args):
    """Run the database rebuild command."""
    database.rebuild()
    print(f"Rebuilt {config.DB_PATH}")


def cmd_compare(args):
    """Run matching and problem detection for simple and full rule sets."""
    conn = database.connect()
    inputs = report.load_analysis_inputs(conn)
    golden_rows, golden_by_id, works_by_id, works_by_record, kept_ids, neighbours, lookups = inputs
    years = {int(item) for item in args.years} if args.years else None
    database.clear_compare(conn)
    matches_by_set = {}
    findings_by_set = {}
    for rule_set in ("simple", "full"):
        rules = match.RULE_SETS[rule_set]
        matches, findings = match.analyze(
            golden_rows,
            works_by_id,
            works_by_record,
            kept_ids,
            set(kept_ids),
            neighbours,
            lookups,
            rules,
            year_filter=years,
        )
        matches_by_set[rule_set] = matches
        findings_by_set[rule_set] = findings
    database.store_compare(conn, matches_by_set, findings_by_set)
    conn.commit()
    missing_problems = (
        "missing_not_in_openalex",
        "missing_outside_default_search",
        "missing_name_not_linked",
        "missing_other_author",
        "missing_split_record",
        "missing_merged_with_other_version",
    )
    for rule_set in ("simple", "full"):
        counts = database.finding_counts(conn, rule_set)
        if rule_set == "simple":
            counts["missing"] = sum(counts.pop(item, 0) for item in missing_problems)
        unmatched = database.count_golden_without_match(conn, rule_set)
        print(f"{rule_set}: golden rows without main match={unmatched}")
        for problem in sorted(counts):
            print(f"  {problem}: {counts[problem]}")
        for finding in findings_by_set[rule_set]:
            title = ""
            if finding.get("golden_id"):
                title = golden_by_id[finding["golden_id"]]["title"][:70]
            elif finding.get("work_id") and finding["work_id"] in works_by_id:
                title = works_by_id[finding["work_id"]]["title"][:70]
            problem = finding["problem"]
            if rule_set == "simple" and problem in missing_problems:
                problem = "missing"
            print(
                f"    [{problem}] year={finding.get('year')} "
                f"golden={finding.get('golden_id')} work={finding.get('work_id')} {title}"
            )
    conn.close()


def cmd_report(args):
    """Run the result file generation command."""
    conn = database.connect()
    report.save_results(conn)
    conn.close()


def cmd_all(args):
    """Run fetch, build, compare and report in sequence."""
    fetch.fetch(refresh=args.refresh)
    database.rebuild()
    print(f"Rebuilt {config.DB_PATH}")
    compare_args = argparse.Namespace(years=None)
    cmd_compare(compare_args)
    conn = database.connect()
    report.save_results(conn)
    conn.close()


def cmd_agent(args):
    """Run the local agent on the practice, real and trap cases."""
    from . import agent

    agent.run_agent(practice=args.practice, model=args.model, round_no=args.round)


def cmd_enrich(args):
    """Download extra OpenAlex topics and arXiv records into saved files."""
    conn = database.connect()
    enrich.fetch_topics(conn)
    conn.close()
    enrich.fetch_arxiv()


def cmd_site(args):
    """Build the static HTML report page."""
    site.build_site()


def build_parser():
    """Create the command line argument parser."""
    parser = argparse.ArgumentParser(prog="rrlab_check")
    sub = parser.add_subparsers(dest="command", required=True)
    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("--refresh", action="store_true")
    p_fetch.set_defaults(func=cmd_fetch)
    p_build = sub.add_parser("build")
    p_build.set_defaults(func=cmd_build)
    p_compare = sub.add_parser("compare")
    p_compare.add_argument("--years", nargs="*", type=int, default=None)
    p_compare.set_defaults(func=cmd_compare)
    p_report = sub.add_parser("report")
    p_report.set_defaults(func=cmd_report)
    p_all = sub.add_parser("all")
    p_all.add_argument("--refresh", action="store_true")
    p_all.set_defaults(func=cmd_all)
    p_agent = sub.add_parser("agent")
    p_agent.add_argument("--practice", action="store_true")
    p_agent.add_argument(
        "--model",
        choices=("both", "qwen3-8b_v2", "deepseek-flash_v2"),
        default="both",
    )
    p_agent.add_argument("--round", type=int, default=1)
    p_agent.set_defaults(func=cmd_agent)
    p_enrich = sub.add_parser("enrich")
    p_enrich.set_defaults(func=cmd_enrich)
    p_site = sub.add_parser("site")
    p_site.set_defaults(func=cmd_site)
    return parser


def main():
    """Parse arguments and dispatch to the selected command."""
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
