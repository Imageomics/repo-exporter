from datetime import datetime, timedelta, timezone
from github import Github, GithubException, Auth
import pandas as pd
from tqdm import tqdm
import yaml
import re
import time

from repo_exporter.base import BaseExporter
from concurrent.futures import ThreadPoolExecutor, as_completed

PACKAGE_REQUIREMENT_FILES = [
    # Python
    "requirements.txt", "environment.yaml", "environment.yml", "pyproject.toml",
    # R
    "DESCRIPTION", "renv.lock", "packrat/packrat.lock",
    # JavaScript / HTML
    "package.json", "package-lock.json", "yarn.lock", "bower.json",
]

# DOI registrant prefixes for known paper-hosting publishers.
DOI_REGISTRANT_PREFIXES = {
    "48550": "arXiv",
    "1109": "IEEE",
    "1111": "Wiley",
    "1073": "PNAS",
    "1126": "Science / AAAS",
    "7717": "PeerJ",
    "1038": "Nature",
    "1007": "Springer",
    "1145": "ACM",
    "1101": "bioRxiv / Cold Spring Harbor",
    "1080": "Taylor & Francis",
}

_DOI_PUB_CODES = "|".join(DOI_REGISTRANT_PREFIXES)
_KNOWN_PUBLISHER_DOI_PATTERN = (
    rf"https?://doi\.org/10\.(?:{_DOI_PUB_CODES})/[A-Za-z0-9\-./]+"
)

# Direct (non-DOI) URL patterns for known paper-hosting publishers.
PAPER_HOST_DOMAINS = {
    "arxiv.org": "arXiv",
    "ieeexplore.ieee.org": "IEEE",
    "onlinelibrary.wiley.com": "Wiley",
    "www.pnas.org": "PNAS",
    "www.science.org": "Science / AAAS",
    "peerj.com": "PeerJ",
    "www.nature.com": "Nature",
    "link.springer.com": "Springer",
    "dl.acm.org": "ACM",
    "www.biorxiv.org": "bioRxiv / Cold Spring Harbor",
    "www.researchgate.net": "ResearchGate",
    "www.tandfonline.com": "Taylor & Francis",
}

_PAPER_HOST_DOMAIN_CODES = "|".join(re.escape(d) for d in PAPER_HOST_DOMAINS)
_KNOWN_PAPER_HOST_PATTERN = (
    rf"https?://(?:[A-Za-z0-9-]+\.)*(?:{_PAPER_HOST_DOMAIN_CODES})/[A-Za-z0-9_\-./]+"
)

# Only recompute contributor stats for repos with commits in this window;
# otherwise reuse the value already in the sheet.
STATS_LOOKBACK_DAYS = 7
CONTRIBUTORS_COL = "Top 4 Contributors (lines of code changes)"

class GitHubExporter(BaseExporter):
    """
    Exports GitHub org repo metadata to a Google Sheet.
    """
    
    VALID_REPO_TYPES = {"all", "forks", "sources", "member"}

    @classmethod
    def _parse_repo_types(cls, repo_type) -> list[str]:
        """
        Normalize repo_type (None, a string, a comma-separated string, or a
        list of strings) into an ordered, de-duplicated list of GitHub repo
        types. "all" already includes every other type, so if it appears the
        result is just ["all"].

        Parameters:
        ------------
        repo_type - None, String, or list of Strings. Requested repo type(s).
        """
        if repo_type is None:
            raw = ["all"]
        elif isinstance(repo_type, str):
            raw = repo_type.split(",")
        else:
            raw = [part for item in repo_type for part in item.split(",")]

        types = []
        for t in raw:
            t = t.strip().lower()
            if t and t not in types:
                types.append(t)
        if not types:
            types = ["all"]

        invalid = [t for t in types if t not in cls.VALID_REPO_TYPES]
        if invalid:
            message = (
                f'Invalid repo_type(s): {", ".join(sorted(invalid))}. '
                f'Must be from: {", ".join(sorted(cls.VALID_REPO_TYPES))}.'
            )
            if {"public", "private"} & set(invalid):
                message += " To filter by visibility, use --repo-visibility (GH_REPO_VISIBILITY) instead."
            raise ValueError(message)

        if "all" in types:
            return ["all"]
        return types

    def __init__(self, org_name: str, spreadsheet_id: str, sheet_name: str, creds_path: str, 
                 token: str | None = None, repo_type: str | list[str] | None = None, 
                 repo_visibility: str | None = None, 
                 error_mode: str = "console", error_log_path: str | None = None):
        """
        Parameters:
        ------------
        token          - String. GitHub personal access token.
        org_name       - String. GitHub organization name.
        spreadsheet_id - String. Google Sheets spreadsheet ID.
        sheet_name     - String. Sheet tab name.
        creds_path     - String. Path to service_account.json.
        repo_type      - String | list[str] | None. Repo type(s) to fetch (all, forks, sources, member). Accepts several, e.g. ["forks", "sources"] or "forks,sources".
        repo_visibility - String | None. Visibility filter: all, public, or private. Defaults to all.
        error_mode     - String. One of "console", "log", "column" (default: "console").
        error_log_path - String | None. Path for error_mode="log" (default: repo_exporter_errors.log).
        """
        super().__init__(org_name, spreadsheet_id, sheet_name, creds_path,
                         repo_visibility=repo_visibility, error_mode=error_mode, error_log_path=error_log_path)
        self.token = token
        self.repo_types = self._parse_repo_types(repo_type)
        self.gh = Github(auth=Auth.Token(token)) if token else Github()
        self.existing_df = pd.DataFrame()
        self._pending_contributors: list = []
        self._skip_stats: set[str] = set()
        
    @property
    def red_columns(self) -> set[str]:
        return {
            "README",
            "License",
            ".gitignore",
            "Package Requirements",
            "CITATION",
        }

    @property
    def secondary_columns(self) -> set[str]:
        return {
            ".zenodo.json",
            "CONTRIBUTING",
            "AGENTS",
            "Website Reference",
            "Dataset",
            "Model",
            "Paper Association",
            "DOI for GitHub Repo",
        }

    def _load_existing_sheet(self) -> None:
        """
        Pre-load Repository Name, Date Created, Created By, and the top
        contributors column from the existing sheet, so get_repo_creator can
        skip re-fetching commit history and unchanged repos can reuse their
        contributors value.
        """
        try:
            sheet = self._get_sheet()
            all_values = sheet.get_all_values()

            if len(all_values) > 2:
                headers = all_values[1]
                rows = all_values[2:]
                full_df = pd.DataFrame(rows, columns=headers)
                wanted = ["Repository Name", "Date Created", "Created By", CONTRIBUTORS_COL]
                self.existing_df = full_df[[c for c in wanted if c in full_df.columns]].copy()
                self.existing_df["Repository Name"] = self.existing_df["Repository Name"].apply(
                    lambda v: self.extract_display_name(v) if isinstance(v, str) else ""
                )
        except Exception as e:
            print(f"Warning: Could not load existing sheet data: {e}")

    def fetch_repos(self) -> list:
        """
        Fetch all repos for each requested type. Pre-load existing sheet data to avoid
        recomputing Created By for repos already tracked, trigger
        contributor-stats computation for every repo up front, and sort
        smallest-first so small repos clear the main pass quickly while
        large repos' stats keep computing in the background.
        """
        try:
            org = self.gh.get_organization(self.org_name)
        except Exception as e:
            raise RuntimeError(f'Could not access org "{self.org_name}": {e}')

        repos = []
        seen = set()
        for repo_type in self.repo_types:
            for repo in org.get_repos(type=repo_type):
                if repo.full_name in seen:
                    continue
                seen.add(repo.full_name)
                repos.append(repo)
        print(f"Total repos fetched: {len(repos)}")
        repos = self._filter_by_visibility(repos)

        self._load_existing_sheet()
        print(f"Existing sheet data shape: {self.existing_df.shape}")

        stats_repos = self._select_repos_needing_stats(repos)
        print(f"Contributor stats needed for {len(stats_repos)}/{len(repos)} repos "
              f"(recent commits or no existing value)")

        print("Pre-warming contributor stats cache...")
        self._prewarm_stats_cache(stats_repos)

        repos.sort(key=lambda r: r.size)

        return repos

    def _error_repo_name(self, repo_args) -> str:
        """
        Build a HYPERLINK formula for a repo whose fetch failed, using only
        the name/html_url already present on the repo object from
        org.get_repos() -- no extra API call needed.

        Parameters:
        ------------
        repo_args - A single PyGitHub Repository object (GitHub repos aren't tuples).
        """
        repo = repo_args[0] if isinstance(repo_args, tuple) else repo_args
        name = getattr(repo, "name", None)
        url = getattr(repo, "html_url", None)
        if name and url:
            return f'=HYPERLINK("{url}", "{name}")'
        return str(name or repo)

    def has_file(self, repo, *paths: str) -> str:
        """
        Return "Yes" if any of the given paths exist in the repo, else "No".

        Parameters:
        ------------
        repo  - PyGitHub Repository object.
        paths - One or more file paths to check.
        """
        for path in paths:
            try:
                if repo.get_contents(path):
                    return "Yes"
            except GithubException:
                continue
        return "No"

    def has_readme(self, repo) -> str:
        """
        Return "Yes" if the repo has a README, else "No".

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            if repo.get_readme():
                return "Yes"
            return "No"
        except GithubException:
            return "No"
        
    def has_license(self, repo) -> str:
        """
        Return "Yes" if the repo has a license file, else "No".

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            if repo.get_license():
                return "Yes"
            return "No"
        except GithubException:
            return "No"
        
    def get_num_branches(self, repo) -> int | str:
        """
        Return the total number of branches, or "N/A" on failure.

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            return repo.get_branches().totalCount
        except Exception:
            return "N/A"

    def get_repo_creator(self, repo) -> str:
        """
        Return the creator of the repo.
        Checks existing sheet data first to avoid re-fetching commit history.

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            if (
                self.existing_df is not None
                and not self.existing_df.empty
                and {"Repository Name", "Date Created", "Created By"}.issubset(self.existing_df.columns)
            ):
                repo_name = repo.name
                date_created = repo.created_at.strftime("%Y-%m-%d")
                match = self.existing_df.loc[
                    (self.existing_df["Repository Name"] == repo_name) &
                    (self.existing_df["Date Created"] == date_created)
                ].copy()
                if not match.empty:
                    existing_creator = match.iloc[0].get("Created By")
                    if isinstance(existing_creator, str):
                        existing_creator = existing_creator.strip()
                        if existing_creator and existing_creator != "N/A":
                            return existing_creator

            commits = repo.get_commits()
            total = commits.totalCount
            if not total:
                return "N/A"

            per_page = getattr(getattr(repo, "_requester", None), "per_page", 30) or 30
            last_page = (total - 1) // per_page
            oldest_page = commits.get_page(last_page)
            oldest_commit = oldest_page[-1] if oldest_page else None
            author = oldest_commit.author if oldest_commit else None
            return f"{author.name} ({author.login})" if author else "N/A"

        except Exception as e:
            tqdm.write(f"Warning: Could not determine creator for {repo.name}: {e}")
            return "N/A"
    
    def _get_top_contributors_commits(self, repo, top_n: int = 4) -> str:
        """
        Fallback: rank contributors by commit count instead of lines changed.

        Parameters:
        ------------
        repo   - PyGitHub Repository object.
        top_n  - Integer. Number of top contributors to return.
        """
        try:
            contributors = repo.get_contributors()
            top_n_contributors = []
            for i, contributor in enumerate(contributors):
                if i >= top_n:
                    break
                top_n_contributors.append(f"{contributor.name} ({contributor.login})")

            result = ", ".join(top_n_contributors) if top_n_contributors else "N/A"
            return f"{result} (commit-based)" if result != "N/A" else "N/A"
        except Exception:
            return "N/A"

    def _format_contributor_stats(self, stats, top_n: int = 4) -> str:
        """
        Rank already-fetched contributor stats by lines changed and format
        the top N as a comma-separated string.

        Parameters:
        ------------
        stats  - List of PyGitHub StatsContributor objects.
        top_n  - Integer. Number of top contributors to return.
        """
        contributors = []
        for contributor in stats:
            author = getattr(contributor, "author", None)
            if author is None:
                continue
            name = getattr(author, "name", None) or getattr(author, "login", "Unknown")
            login = getattr(author, "login", "unknown")
            total_additions = sum(week.a for week in contributor.weeks)
            total_deletions = sum(week.d for week in contributor.weeks)
            contributors.append((name, login, total_additions + total_deletions))
            
        top_n_contributors = sorted(contributors, key=lambda x: x[2], reverse=True)[:top_n]
        return ", ".join(f"{name} ({login})" for name, login, _ in top_n_contributors)

    def _get_existing_contributors(self, repo_name: str) -> str | None:
        """
        Return the contributors value already in the sheet for repo_name, or
        None if there isn't a usable one (missing, empty, "N/A", or a
        commit-based fallback that is worth retrying).

        Parameters:
        ------------
        repo_name - String. Repository name (not the HYPERLINK formula).
        """
        if self.existing_df.empty or CONTRIBUTORS_COL not in self.existing_df.columns:
            return None
        match = self.existing_df.loc[self.existing_df["Repository Name"] == repo_name]
        if match.empty:
            return None
        value = match.iloc[0][CONTRIBUTORS_COL]
        if pd.isna(value):
            return None
        value = str(value).strip()
        if not value or value == "N/A" or "(commit-based)" in value:
            return None
        return value

    def _has_recent_commits(self, repo, days: int = STATS_LOOKBACK_DAYS) -> bool:
        """
        Return True if the repo has commits in the last `days` days.
        Checks repo.pushed_at first (no API call), then confirms with a
        single get_commits(since=...) call. Returns True on any error so
        a failed check never causes stats to be skipped.

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        days - Integer. Size of the lookback window.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        try:
            pushed_at = repo.pushed_at
            if pushed_at is not None:
                if pushed_at.tzinfo is None:
                    pushed_at = pushed_at.replace(tzinfo=timezone.utc)
                if pushed_at < cutoff:
                    return False
            return bool(repo.get_commits(since=cutoff).get_page(0))
        except Exception:
            return True

    def _needs_stats(self, repo) -> bool:
        """
        A repo needs fresh contributor stats if the sheet has no usable
        value for it, or if it had commits in the lookback window.

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        if self._get_existing_contributors(repo.name) is None:
            return True
        return self._has_recent_commits(repo)

    def _select_repos_needing_stats(self, repos: list) -> list:
        """
        Split repos into those needing fresh stats (returned) and those
        whose existing sheet value is reused (recorded in self._skip_stats).

        Parameters:
        ------------
        repos - List of PyGitHub Repository objects.
        """
        needs = []
        self._skip_stats = set()
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = {executor.submit(self._needs_stats, repo): repo for repo in repos}
            for future in as_completed(futures):
                repo = futures[future]
                try:
                    needs_stats = future.result()
                except Exception:
                    # Fail safe: if the check itself breaks, recompute stats.
                    needs_stats = True
                if needs_stats:
                    needs.append(repo)
                else:
                    self._skip_stats.add(repo.name)
        return needs
    
    def _prewarm_stats_cache(self, repos: list) -> None:
        """
        Fire a get_stats_contributors() trigger call for every repo up
        front, before the main pass starts. GitHub computes contributor
        stats asynchronously once triggered -- this call just starts that
        computation; it doesn't wait for or return the result. Firing it
        here, for every repo at once, gives large/slow repos the entire
        script runtime to finish in the background, instead of only
        whatever time is left after the main pass reaches them.

        Parameters:
        ------------
        repos - List of PyGitHub Repository objects.
        """
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(self._safe_trigger_stats, repo) for repo in repos]
            for future in as_completed(futures):
                future.result()

    @staticmethod
    def _safe_trigger_stats(repo) -> None:
        """
        Call get_stats_contributors() purely to trigger GitHub's async
        computation; the return value is discarded and any error is
        swallowed since get_top_contributors_fast/resolve_contributor_stats
        will handle the real fetch and its own errors later.

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            repo.get_stats_contributors()
        except Exception:
            pass
        
    def get_top_contributors_fast(self, repo, top_n: int = 4) -> tuple[str | None, bool]:
        """
        Single non-blocking attempt to get contributor stats -- no sleep/retry.
        Returns (formatted_value, ready). When ready is False, GitHub hasn't
        cached stats for this repo yet and the caller should defer it to a
        second pass rather than block waiting here.

        Parameters:
        ------------
        repo   - PyGitHub Repository object.
        top_n  - Integer. Number of top contributors to return.
        """
        try:
            stats = repo.get_stats_contributors()
        except Exception:
            stats = None

        if stats:
            return self._format_contributor_stats(stats, top_n), True
        return None, False

    def resolve_contributor_stats(self, repo, top_n: int = 4) -> str:
        """
        Second-pass resolution for a repo whose stats weren't ready on the
        first attempt. Retries with a short wait, then falls back to
        commit-based ranking if GitHub still hasn't finished computing.

        Parameters:
        ------------
        repo   - PyGitHub Repository object.
        top_n  - Integer. Number of top contributors to return.
        """
        stats = None
        for attempt in range(2):
            try:
                stats = repo.get_stats_contributors()
            except Exception:
                stats = None
            if stats:
                break
            if attempt == 0:
                time.sleep(15)

        if not stats:
            tqdm.write(f"  Falling back to commit-based for {repo.name}...")
            return self._get_top_contributors_commits(repo, top_n)

        return self._format_contributor_stats(stats, top_n)

    def get_primary_language(self, repo) -> str:
        """
        Return the primary programming language of the repo, or "N/A".

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            languages = repo.get_languages()
            if not languages:
                return "N/A"
            return max(languages, key=languages.get)
        except Exception:
            return "N/A"

    def get_keywords(self, repo) -> str:
        """
        Return the repo's GitHub topics (the tags under "About") as a
        comma-separated string, or "N/A" if there are none.

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            topics = repo.topics
            if not topics:
                return "N/A"
            return ", ".join(topics)
        except Exception:
            return "N/A"
        
    def is_valid_doi(self, doi: str | None) -> bool:
        """
        Return True if doi is a valid, Zenodo-issued DOI.

        Parameters:
        ------------
        doi - String | None. DOI string to validate.
        """
        if not doi or not isinstance(doi, str):
            return False
        doi = doi.strip()
        if not re.match(r"^10\.\d{4,}/\S+$", doi, re.IGNORECASE):
            return False
        if "zenodo" not in doi.lower():
            return False
        return True

    def has_doi(self, repo, readme: str = "") -> str:
        """
        Check CITATION.cff for a valid Zenodo DOI, falling back to a Zenodo DOI
        badge in the README if CITATION.cff has no valid DOI.
        Returns a DOI URL or "No".

        Parameters:
        ------------
        repo   - PyGitHub Repository object.
        readme - String. Lowercased README content, used for the badge fallback.
        """
        try:
            content_file = repo.get_contents("CITATION.cff")
            citation = content_file.decoded_content.decode("utf-8")
            data = yaml.safe_load(citation)
            if not isinstance(data, dict):
                return "No"

            doi = data.get("doi")
            if self.is_valid_doi(doi):
                return "https://doi.org/" + doi

            identifiers = data.get("identifiers", [])
            if isinstance(identifiers, list):
                for identifier in identifiers:
                    if not isinstance(identifier, dict):
                        continue
                    if identifier.get("type", "").lower() == "doi":
                        val = identifier.get("value")
                    elif "doi" in identifier:
                        val = identifier.get("doi")
                    else:
                        continue
                    if self.is_valid_doi(val):
                        return "https://doi.org/" + val

        except Exception:
            pass

        # Fall back to a Zenodo DOI badge in the README, e.g.
        # [![DOI](https://zenodo.org/badge/647846144.svg)](https://doi.org/10.5281/zenodo.16755893)
        try:
            if readme:
                badge_match = re.search(
                    r"\[!\[DOI\]\(https?://zenodo\.org/badge/\d+\.svg\)\]\((https?://\S+?)\)",
                    readme,
                    re.IGNORECASE,
                )
                if badge_match:
                    return badge_match.group(1).rstrip(").],};:>\"'")
        except Exception:
            pass

        return "No"

    def get_dataset(self, readme: str, repo_name: str) -> str:
        """
        Search README for a linked HuggingFace dataset/collection or GitHub data folder.
        Returns a HYPERLINK formula or "No".

        Parameters:
        ------------
        readme    - String. README content (lowercased).
        repo_name - String. Name of the repo (lowercased).
        """
        try:
            patterns = [
                r"https?://huggingface\.co/datasets/[^\s]+",
                rf"https?://github\.com/imageomics/{repo_name}/tree/main/data[^\s]*",
                r"https?://huggingface\.co/collections/[^\s]+",
            ]
            for pattern in patterns:
                match = re.search(pattern, readme, flags=re.IGNORECASE)
                if match:
                    url = match.group(0).rstrip(").],};:>\"'").replace('"', '""')
                    return f'=HYPERLINK("{url}", "Yes")'
            return "No"
        except Exception:
            return "No"

    def get_model(self, readme: str) -> str:
        """
        Search README for a linked HuggingFace model under the imageomics org.
        Returns a HYPERLINK formula or "No".

        Parameters:
        ------------
        readme - String. README content.
        """
        try:
            hf_pattern = r"https?://huggingface\.co/imageomics/[A-Za-z0-9_\-./]+"
            hf_match = re.search(hf_pattern, readme)
            if hf_match:
                url = hf_match.group(0).rstrip(").],};:>\"'").replace('"', '""')
                return f'=HYPERLINK("{url}", "Yes")'
            return "No"
        except Exception:
            return "No"

    # Publisher labels considered preprints rather than final publications.
    PREPRINT_LABELS = {"arXiv", "bioRxiv / Cold Spring Harbor"}

    @staticmethod
    def _is_preprint_doi(url: str) -> bool:
        """
        Return True if url is a DOI link whose registrant prefix maps to a
        preprint publisher (arXiv, bioRxiv).

        Parameters:
        ------------
        url - String. A doi.org URL.
        """
        match = re.search(r"doi\.org/10\.(\d+)/", url, re.IGNORECASE)
        if not match:
            return False
        return DOI_REGISTRANT_PREFIXES.get(match.group(1)) in GitHubExporter.PREPRINT_LABELS

    @staticmethod
    def _is_preprint_host(url: str) -> bool:
        """
        Return True if url's domain maps to a preprint publisher (arXiv, bioRxiv).

        Parameters:
        ------------
        url - String. A direct paper-host URL.
        """
        url_lower = url.lower()
        for domain, label in PAPER_HOST_DOMAINS.items():
            if domain in url_lower:
                return label in GitHubExporter.PREPRINT_LABELS
        return False

    def _find_paper_matches(self, text: str) -> list[tuple[int, bool, bool, str]]:
        """
        Find every known-publisher DOI and direct-host paper link in text.

        Returns a list of (position, is_doi, is_preprint, cleaned_url) tuples
        so get_associated_paper can rank matches by publication status, DOI
        preference, and position in the text.

        Parameters:
        ------------
        text - String to search.
        """
        matches = []
        for pattern, is_doi in [(_KNOWN_PUBLISHER_DOI_PATTERN, True),
                                 (_KNOWN_PAPER_HOST_PATTERN, False)]:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                url = m.group(0).rstrip(").],};:>\"'")
                is_preprint = self._is_preprint_doi(url) if is_doi else self._is_preprint_host(url)
                matches.append((m.start(), is_doi, is_preprint, url))
        return matches

    def get_associated_paper(self, readme: str, homepage: str | None = None) -> str:
        """
        Check the README and then homepage as fallback for a link to an
        associated paper, matched against known publisher DOI and direct
        URL patterns. Publications are preferred over preprints, DOI links
        are preferred over direct URLs, and ties are broken by whichever
        link appears first in the text. 
        
        Returns a HYPERLINK formula pointing to the paper if found, or "No".

        Parameters:
        ------------
        readme   - String. README content.
        homepage - String | None. Repo homepage URL as a fallback.
        """
        try:
            for text in (readme, homepage or ""):
                matches = self._find_paper_matches(text)
                if matches:
                    best = min(matches, key=lambda m: (m[2], not m[1], m[0]))
                    return f'=HYPERLINK("{best[3]}", "Yes")'
            return "No"
        except Exception:
            return "No"

    def get_website_reference(self, homepage: str | None) -> str:
        """
        Return a HYPERLINK formula for the repo homepage if it is an actual website
        (not arxiv, huggingface, or doi). Returns "No" otherwise.

        Parameters:
        ------------
        homepage - String | None. The repo homepage URL.
        """
        try:
            if not homepage:
                return "No"
            external_patterns = ["arxiv.org", "huggingface.co", "hf.co", "doi.org"]
            if any(pattern in homepage.lower() for pattern in external_patterns):
                return "No"
            cleaned = homepage.rstrip(").],};:>\"'").replace('"', '""')
            return f'=HYPERLINK("{cleaned}", "Yes")'
        except Exception:
            return "No"

    def get_repo_info(self, repo) -> dict[str, str | int]:
        """
        Return a metadata dict for a single GitHub repo.

        Parameters:
        ------------
        repo - PyGitHub Repository object.
        """
        try:
            readme_content_lower = repo.get_readme().decoded_content.decode("utf-8", errors="ignore").lower()
        except Exception:
            readme_content_lower = ""

        contributors_value = None
        if repo.name in self._skip_stats:
            contributors_value = self._get_existing_contributors(repo.name)

        if contributors_value is None:
            contributors_value, ready = self.get_top_contributors_fast(repo, 4)
            if not ready:
                self._pending_contributors.append(repo)
            
        return {
            "_repo_key": repo.name,
            "Repository Name": f'=HYPERLINK("{repo.html_url}", "{repo.name}")',
            "Description": repo.description or "N/A",
            "Keywords": self.get_keywords(repo),
            "Date Created": repo.created_at.strftime("%Y-%m-%d"),
            "Last Updated": repo.updated_at.strftime("%Y-%m-%d"),
            "Created By": self.get_repo_creator(repo),
            "Top 4 Contributors (lines of code changes)": contributors_value,
            "Stars": repo.stargazers_count,
            "# of Branches": self.get_num_branches(repo),
            "README": self.has_readme(repo),
            "License": self.has_license(repo),
            ".gitignore": self.has_file(repo, ".gitignore"),
            "Package Requirements": self.has_file(repo, *PACKAGE_REQUIREMENT_FILES),
            "CITATION": self.has_file(repo, "CITATION.cff"),
            ".zenodo.json": self.has_file(repo, ".zenodo.json"),
            "CONTRIBUTING": self.has_file(repo, "CONTRIBUTING.md"),
            "AGENTS": self.has_file(repo, "AGENTS.md"),
            "Language": self.get_primary_language(repo),
            "Visibility": "Private" if repo.private else "Public",
            "Is Fork": "Yes" if repo.fork else "No",
            "Has Forks": repo.forks_count if repo.forks_count > 0 else "No",
            "Archived": "Yes" if repo.archived else "No",
            "Inactive": self.is_inactive(repo.updated_at),
            "Website Reference": self.get_website_reference(repo.homepage),
            "Dataset": self.get_dataset(readme_content_lower, repo.name.lower()),
            "Model": self.get_model(readme_content_lower),
            "Paper Association": self.get_associated_paper(readme_content_lower, repo.homepage),
            "DOI for GitHub Repo": self.has_doi(repo, readme_content_lower),
        }
        
    def has_pending_work(self) -> bool:
        return bool(self._pending_contributors)

    def resolve_pending(self, data: list[dict]) -> None:
        """
        Resolve contributor stats for repos deferred during the main pass,
        using a second, smaller ThreadPoolExecutor. By now, GitHub has had
        the entire main-pass duration to finish computing stats in the
        background, so this pass should mostly resolve fast.
        """
        if not self._pending_contributors:
            return

        rows_by_key = {row["_repo_key"]: row for row in data}

        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = {
                executor.submit(self.resolve_contributor_stats, repo): repo
                for repo in self._pending_contributors
            }
            for future in as_completed(futures):
                repo = futures[future]
                try:
                    value = future.result(timeout=90)
                except Exception:
                    value = self._get_top_contributors_commits(repo, 4)

                row = rows_by_key.get(repo.name)
                if row is not None:
                    row["Top 4 Contributors (lines of code changes)"] = value

    