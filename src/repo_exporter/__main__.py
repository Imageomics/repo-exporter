import argparse
import os

from dotenv import load_dotenv
load_dotenv()

from repo_exporter.github import GitHubExporter
from repo_exporter.huggingface import HuggingFaceExporter
from .__about__ import __version__ as version

GH_ORG_NAME = os.getenv("GH_ORG_NAME")
GH_TOKEN = os.getenv("GH_TOKEN")
GH_SHEET_NAME = os.getenv("GH_SHEET_NAME", "GH-Repos")
GH_REPO_TYPE = os.getenv("GH_REPO_TYPE", "all")
ERROR_MODE = os.getenv("ERROR_MODE", "console")
ERROR_LOG_PATH = os.getenv("ERROR_LOG_PATH", "repo_exporter_errors.log")
GH_REPO_VISIBILITY = os.getenv("GH_REPO_VISIBILITY", "all")

HF_ORG_NAME = os.getenv("HF_ORG_NAME")
HF_TOKEN = os.getenv("HF_TOKEN")
HF_REPO_TYPE = os.getenv("HF_REPO_TYPE", "all") 
HF_SHEET_NAME = os.getenv("HF_SHEET_NAME", "HF-Repos")
HF_REPO_VISIBILITY = os.getenv("HF_REPO_VISIBILITY", "all")

SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
GOOGLE_CREDENTIALS_PATH = os.getenv("GOOGLE_CREDENTIALS_PATH", "service_account.json")


def export_repos(
    platform: str,
    token: str | None = None,
    org_name: str | None = None,
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    creds_path: str | None = None,
    repo_type: str | list[str] | None = None,
    repo_visibility: str | None = None,
    error_mode: str | None = None,
    error_log_path: str | None = None,
    repo_list: list[str] | dict[str, list[str]] | None = None,
) -> None:
    """
    Build the appropriate exporter for the given platform and run it.

    Parameters:
    ------------
    platform       - String. One of "github", "huggingface".
    token          - String | None. API token for the platform.
    org_name       - String | None. Org name; falls back to GH_ORG_NAME / HF_ORG_NAME env var
                     (only when no repo_list is given). Use this OR repo_list, not both.
    spreadsheet_id - String | None. Google Sheets spreadsheet ID; falls back to SPREADSHEET_ID env var.
    sheet_name     - String | None. Sheet tab name; falls back to platform default.
    creds_path     - String | None. Path to service_account.json; falls back to GOOGLE_CREDENTIALS_PATH env var.
    repo_type      - String | list[str] | None. Repo type filter. GitHub: one or more of all, forks, sources, member. HuggingFace: one or more of all, model, dataset, space (e.g. ["model", "dataset"]). Falls back to GH_REPO_TYPE / HF_REPO_TYPE env var depending on platform. Ignored when repo_list is given.
    repo_visibility - String | None. Visibility filter: all, public, or private. Falls back to GH_REPO_VISIBILITY / HF_REPO_VISIBILITY env var depending on platform. Ignored when repo_list is given.
    error_mode     - String | None. "console", "log", or "column"; falls back to ERROR_MODE env var (default "console").
    error_log_path - String | None. Path for error_mode="log"; falls back to ERROR_LOG_PATH env var.
    repo_list      - List | Dict | None. Export exactly these repos instead of an org's repos.
                     GitHub: list of "owner/repo". Hugging Face: {"models": [...], "datasets": [...], "spaces": [...]}.
    """
    platform = platform.strip().lower()
    spreadsheet_id = spreadsheet_id or SPREADSHEET_ID
    creds_path = creds_path or GOOGLE_CREDENTIALS_PATH
    error_mode = error_mode or ERROR_MODE
    error_log_path = error_log_path or ERROR_LOG_PATH

    if org_name and repo_list:
        raise ValueError("Provide either an org name or a repo list, not both.")

    if platform == "github":

        token = (token or GH_TOKEN or "").strip() or None
        org_name = None if repo_list else (org_name or GH_ORG_NAME)
        sheet_name = sheet_name or GH_SHEET_NAME
        repo_type = repo_type or GH_REPO_TYPE
        repo_visibility = repo_visibility or GH_REPO_VISIBILITY

        required = {}
        if not repo_list:
            required["GH_ORG_NAME (or pass --repos)"] = org_name
        required["SPREADSHEET_ID"] = spreadsheet_id
        _validate_required(required)

        exporter = GitHubExporter(
            token=token,
            org_name=org_name,
            spreadsheet_id=spreadsheet_id,
            sheet_name=sheet_name,
            creds_path=creds_path,
            repo_type=repo_type,
            error_mode=error_mode,
            error_log_path=error_log_path,
            repo_visibility=repo_visibility,
            repo_list=repo_list,
        )

    elif platform == "huggingface":
        token = (token or HF_TOKEN or "").strip() or None
        org_name = None if repo_list else (org_name or HF_ORG_NAME)
        sheet_name = sheet_name or HF_SHEET_NAME
        repo_type = repo_type or HF_REPO_TYPE
        repo_visibility = repo_visibility or HF_REPO_VISIBILITY

        required = {}
        if not repo_list:
            required["HF_ORG_NAME (or pass --models/--datasets/--spaces)"] = org_name
        required["SPREADSHEET_ID"] = spreadsheet_id
        _validate_required(required)

        exporter = HuggingFaceExporter(
            token=token,
            org_name=org_name,
            spreadsheet_id=spreadsheet_id,
            sheet_name=sheet_name,
            creds_path=creds_path,
            repo_type=repo_type,
            error_mode=error_mode,
            error_log_path=error_log_path,
            repo_visibility=repo_visibility,
            repo_list=repo_list,
            
        )

    else:
        raise ValueError(f"Unknown platform: {platform}")

    exporter.run()

def _validate_required(required_vars: dict) -> None:
    """
    Raise ValueError listing any missing required variables.

    Parameters:
    ------------
    required_vars - Dict mapping variable name to its current value.
    """
    missing = [name for name, value in required_vars.items() if not value]
    if missing:
        raise ValueError(
            "Missing required environment variables: "
            f"{', '.join(missing)}. Set them in your shell/.env or in the GitHub Actions workflow env."
        )

def create_parser():
    parser = argparse.ArgumentParser(description='Export GitHub or Hugging Face repository metadata to Google Sheets.')

    parser.add_argument('--version', action='version', version=f'repo-exporter {version}')

    subparsers = parser.add_subparsers(title='platform', dest='platform', required=True)

    # Shared args
    spreadsheet_arg = {'help': 'Google Sheets spreadsheet ID (overrides SPREADSHEET_ID in .env)'}
    credentials_arg = {'help': f"Path to service_account.json (overrides GOOGLE_CREDENTIALS_PATH in .env; default: {GOOGLE_CREDENTIALS_PATH})"}
    error_mode_arg = {
        'default': None,
        'choices': ['console', 'log', 'column'],
        'help': f"How to surface repos that fail entirely: 'console' prints to the console only, "
                f"'log' also appends to --error-log-path, "
                f"'column' also writes the error into a Status column in the sheet "
                f"(overrides ERROR_MODE in .env; default: {ERROR_MODE})",
    }
    error_log_path_arg = {
        'default': None,
        'help': f"Path to write errors when --error-mode=log (overrides ERROR_LOG_PATH in .env; default: {ERROR_LOG_PATH})",
    }

    # GitHub command
    gh_parser = subparsers.add_parser("github", help="Export GitHub repositories.")
    gh_parser.add_argument("--org", default=None, help="GitHub org name (overrides GH_ORG_NAME in .env)")
    gh_parser.add_argument(
        "--repos", nargs="+", default=None, metavar="OWNER/REPO",
        help="Export only these repos instead of a whole org (use instead of --org; --repo-type and --repo-visibility are ignored)"
    )
    gh_parser.add_argument("--token", default=None, help="GitHub personal access token (overrides GH_TOKEN in .env)")
    gh_parser.add_argument(
        "--repo-type",
        nargs="+",
        default=None,
        help=f"Repo type filter: all, forks, sources, member. Accepts several, "
             f"e.g. --repo-type forks sources "
             f"(overrides GH_REPO_TYPE in .env, which can be comma-separated, "
             f"e.g. forks,sources; default: {GH_REPO_TYPE})"
    )
    gh_parser.add_argument(
        "--repo-visibility",
        default=None,
        help=f"Visibility filter: all, public, private "
             f"(overrides GH_REPO_VISIBILITY in .env; default: {GH_REPO_VISIBILITY})"
    )
    gh_parser.add_argument("--spreadsheet-id", **spreadsheet_arg)
    gh_parser.add_argument("--sheet-name", default=None, help=f"Sheet tab name (overrides GH_SHEET_NAME in .env; default: {GH_SHEET_NAME})")
    gh_parser.add_argument("--credentials-path", **credentials_arg)
    gh_parser.add_argument("--error-mode", **error_mode_arg)
    gh_parser.add_argument("--error-log-path", **error_log_path_arg)

    # Hugging Face command
    hf_parser = subparsers.add_parser("huggingface", help="Export Hugging Face repositories.")
    hf_parser.add_argument("--org", default=None, help="Hugging Face org name (overrides HF_ORG_NAME in .env)")
    hf_parser.add_argument("--models", nargs="+", default=None, metavar="OWNER/NAME",
                           help="Export only these model repos (use instead of --org)")
    hf_parser.add_argument("--datasets", nargs="+", default=None, metavar="OWNER/NAME",
                           help="Export only these dataset repos (use instead of --org)")
    hf_parser.add_argument("--spaces", nargs="+", default=None, metavar="OWNER/NAME",
                           help="Export only these space repos (use instead of --org)")
    hf_parser.add_argument("--token", default=None, help="Hugging Face token (overrides HF_TOKEN in .env)")
    hf_parser.add_argument(
        "--repo-type",
        nargs="+",
        default=None,
        help=f"Repo type filter: all, model, dataset, space. Accepts several, "
            f"e.g. --repo-type model dataset "
            f"(overrides HF_REPO_TYPE in .env, which can be comma-separated, "
            f"e.g. model,dataset; default: {HF_REPO_TYPE})"    
    )
    hf_parser.add_argument(
        "--repo-visibility",
        default=None,
        help=f"Visibility filter: all, public, private "
             f"(overrides HF_REPO_VISIBILITY in .env; default: {HF_REPO_VISIBILITY})"
    )
    hf_parser.add_argument("--spreadsheet-id", **spreadsheet_arg)
    hf_parser.add_argument("--sheet-name", default=None, help=f"Sheet tab name (overrides HF_SHEET_NAME in .env; default: {HF_SHEET_NAME})")
    hf_parser.add_argument("--credentials-path", **credentials_arg)
    hf_parser.add_argument("--error-mode", **error_mode_arg)
    hf_parser.add_argument("--error-log-path", **error_log_path_arg)
    return parser

def parse_args(input_args=None):
    args = create_parser().parse_args(input_args)
    return args

def _build_hf_repo_list(models, datasets, spaces) -> dict[str, list[str]] | None:
    """
    Combine the --models/--datasets/--spaces CLI values into a repo_list dict,
    or None if none were given.
    """
    repo_list = {"models": models, "datasets": datasets, "spaces": spaces}
    repo_list = {repo_type: ids for repo_type, ids in repo_list.items() if ids}
    return repo_list or None

def main():
    args = parse_args()

    if args.platform == "huggingface":
        repo_list = _build_hf_repo_list(args.models, args.datasets, args.spaces)
    else:
        repo_list = args.repos

    try:
        export_repos(
            platform=args.platform,
            token=args.token,
            org_name=args.org,
            spreadsheet_id=args.spreadsheet_id,
            sheet_name=args.sheet_name,
            creds_path=args.credentials_path,
            repo_type=getattr(args, "repo_type", None),
            error_mode=args.error_mode,
            error_log_path=args.error_log_path,
            repo_visibility=getattr(args, "repo_visibility", None),
            repo_list=repo_list,
        )
    except ValueError as e:
        raise SystemExit(str(e))

if __name__ == "__main__":
    main()