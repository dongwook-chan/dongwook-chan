import argparse
import json
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


START = "<!-- BEGIN OPEN SOURCE CONTRIBUTIONS -->"
END = "<!-- END OPEN SOURCE CONTRIBUTIONS -->"
README = Path(__file__).resolve().parents[1] / "README.md"
EXCLUDED_REPOSITORIES = {
    "drimaaa/test-github",
    "python-mysql-replication-kr/python-mysql-replication",
}

# Licenses confirmed in the repository when GitHub does not identify them.
LICENSE_OVERRIDES = {
    "julien-duponchelle/python-mysql-replication": "Apache-2.0",  # README
    "mysql/mysql-server": "GPL-2.0-only",  # LICENSE
    "rusuly/MySqlCdc": "MIT",  # LICENSE
}

# MySQL bug #105144 mirrors GitHub PR #367, so only the two distinct reports
# (#105297 and #105300) add to the issue count.
MYSQL_REPORTS = (105297, 105300)
MYSQL_TRACKER = (
    "https://bugs.mysql.com/search.php?cmd=display&status=All"
    "&severity=all&reporter=15210918"
)
PG_CHAMELEON_DISCUSSION = (
    "https://github.com/the4thdoctor/pg_chameleon/commit/"
    "38c7a907c36b10053bc0db5232a1cc9ecbfacf83#commitcomment-68288638"
)


def open_source_licenses():
    with urlopen("https://spdx.org/licenses/licenses.json", timeout=20) as response:
        licenses = json.load(response)["licenses"]
    return {
        entry["licenseId"]
        for entry in licenses
        if entry.get("isOsiApproved") or entry.get("isFsfLibre")
    }


def authored_items(login, connection):
    merged_field = "merged" if connection == "pullRequests" else ""
    query = f"""
        query($login: String!, $endCursor: String) {{
          user(login: $login) {{
            {connection}(first: 100, after: $endCursor) {{
              pageInfo {{ hasNextPage endCursor }}
              nodes {{
                {merged_field}
                repository {{ nameWithOwner visibility licenseInfo {{ spdxId }} }}
              }}
            }}
          }}
        }}
    """
    result = subprocess.run(
        [
            "gh", "api", "graphql", "--paginate", "--slurp",
            "-f", f"query={query}", "-f", f"login={login}",
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        timeout=120,
    )
    nodes = [
        node
        for page in json.loads(result.stdout)
        for node in page["data"]["user"][connection]["nodes"]
    ]
    return [node for node in nodes if node["repository"]["visibility"] == "PUBLIC"]


def contribution_counts(login, licenses):
    counts = defaultdict(Counter)
    profile_owner = login.casefold()
    for connection, column in (("issues", "issues"), ("pullRequests", "prs")):
        public_items = authored_items(login, connection)
        print(f"Found {len(public_items)} public {column}.")
        for item in public_items:
            repo = item["repository"]
            name = repo["nameWithOwner"]
            if name.split("/", 1)[0].casefold() == profile_owner:
                continue
            if name.casefold() in EXCLUDED_REPOSITORIES:
                continue
            license_id = (repo["licenseInfo"] or {}).get("spdxId")
            if license_id not in licenses and LICENSE_OVERRIDES.get(name) not in licenses:
                continue
            counts[name][column] += 1
            counts[name]["merged"] += item.get("merged", False)

    counts["mysql/mysql-server"]["issues"] += len(MYSQL_REPORTS)
    return counts


def count_link(count, login, name, query, url=None):
    if count == 0:
        return "0"
    if url is None:
        search = urlencode({
            "q": f"repo:{name} author:{login} {query}",
            "type": "issues" if query == "is:issue" else "pullrequests",
        })
        url = f"https://github.com/search?{search}"
    return f"[{count}]({url})"


def render_table(counts, login):
    rows = [
        "| Repository | Issues | PRs | Merged PRs |",
        "| --- | ---: | ---: | ---: |",
    ]
    total = Counter()
    ordered_repos = sorted(
        counts.items(),
        key=lambda pair: (
            -pair[1]["merged"], -pair[1]["prs"], -pair[1]["issues"], pair[0].lower()
        ),
    )
    for name, count in ordered_repos:
        repo = f"[{name}](https://github.com/{name})"
        if name == "the4thdoctor/pg_chameleon":
            repo += f" ([bug discussion]({PG_CHAMELEON_DISCUSSION}))"
        if name == "mysql/mysql-server":
            repo += f" ([MySQL Bugs reports]({MYSQL_TRACKER}))"
        issues = count_link(
            count["issues"], login, name, "is:issue",
            MYSQL_TRACKER if name == "mysql/mysql-server" and count["issues"] == len(MYSQL_REPORTS) else None,
        )
        prs = count_link(count["prs"], login, name, "is:pr")
        merged = count_link(count["merged"], login, name, "is:pr is:merged")
        rows.append(f"| {repo} | {issues} | {prs} | {merged} |")
        total.update(count)

    rows.append(f"| **Total** | **{total['issues']}** | **{total['prs']}** | **{total['merged']}** |")
    return "\n".join(rows)


def update_readme(login):
    readme = README.read_text(encoding="utf-8")
    if readme.count(START) != 1 or readme.count(END) != 1 or readme.index(START) > readme.index(END):
        raise ValueError("Expected one ordered pair of contribution markers in README.md.")

    counts = contribution_counts(login, open_source_licenses())
    table = render_table(counts, login)
    # Record one check per month so the scheduled workflow can keep an idle repo active.
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    generated = f"{START}\n<!-- Last checked: {month} -->\n\n{table}\n\n"
    updated = readme[:readme.index(START)] + generated + readme[readme.index(END):]
    if updated != readme:
        README.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("login")
    update_readme(parser.parse_args().login)
