"""
Unit tests for src/repo_exporter/__main__.py.

Covers export_repos() platform dispatch and env-var fallback logic,
_validate_required(), the argparse parser (create_parser/parse_args),
and main()'s error handling -- all with GitHubExporter/HuggingFaceExporter
mocked out so no real API/Sheets calls happen.
"""

from unittest.mock import MagicMock, patch

import pytest

from repo_exporter import __main__ as main_module


# export_repos() - platform dispatch and fallbacks

@patch.object(main_module, "GitHubExporter")
def test_export_repos_github_builds_exporter_with_explicit_args(mock_gh_cls, monkeypatch):
    monkeypatch.setattr(main_module, "GH_REPO_VISIBILITY", "all")
    mock_exporter = MagicMock()
    mock_gh_cls.return_value = mock_exporter

    main_module.export_repos(
        platform="github",
        token="tok123",
        org_name="imageomics",
        spreadsheet_id="sheet123",
        sheet_name="GH-Repos",
        creds_path="creds.json",
        repo_type="forks",
        error_mode="log",
        error_log_path="gh-errors.log",
        repo_visibility="all",
    )

    mock_gh_cls.assert_called_once_with(
        token="tok123",
        org_name="imageomics",
        spreadsheet_id="sheet123",
        sheet_name="GH-Repos",
        creds_path="creds.json",
        repo_type="forks",
        error_mode="log",
        error_log_path="gh-errors.log",
        repo_visibility="all",
        repo_list=None,
    )
    mock_exporter.run.assert_called_once()


def test_export_repos_github_defaults_repo_type_when_not_passed(monkeypatch):
    monkeypatch.setattr(main_module, "GH_REPO_TYPE", "all")
    with patch.object(main_module, "GitHubExporter") as mock_gh_cls:
        mock_gh_cls.return_value = MagicMock()

        main_module.export_repos(
            platform="github",
            org_name="imageomics",
            spreadsheet_id="sheet123",
        )

        _, kwargs = mock_gh_cls.call_args
        assert kwargs["repo_type"] == "all"


@patch.object(main_module, "GitHubExporter")
def test_export_repos_github_strips_whitespace_only_token_to_none(mock_gh_cls):
    mock_gh_cls.return_value = MagicMock()

    main_module.export_repos(
        platform="github",
        token="   ",
        org_name="imageomics",
        spreadsheet_id="sheet123",
    )

    _, kwargs = mock_gh_cls.call_args
    assert kwargs["token"] is None


@patch.object(main_module, "HuggingFaceExporter")
def test_export_repos_huggingface_builds_exporter_with_explicit_args(mock_hf_cls, monkeypatch):
    monkeypatch.setattr(main_module, "HF_REPO_TYPE", "all")
    monkeypatch.setattr(main_module, "HF_REPO_VISIBILITY", "all")
    mock_exporter = MagicMock()
    mock_hf_cls.return_value = mock_exporter

    main_module.export_repos(
        platform="huggingface",
        token="hf_tok",
        org_name="imageomics",
        spreadsheet_id="sheet123",
        sheet_name="HF-Repos",
        creds_path="creds.json",
        error_mode="log",
        error_log_path="hf-errors.log",
    )

    mock_hf_cls.assert_called_once_with(
        token="hf_tok",
        org_name="imageomics",
        spreadsheet_id="sheet123",
        sheet_name="HF-Repos",
        creds_path="creds.json",
        repo_type="all",
        error_mode="log",
        error_log_path="hf-errors.log",
        repo_visibility="all",
        repo_list=None,
    )
    mock_exporter.run.assert_called_once()


def test_export_repos_platform_is_case_and_whitespace_insensitive():
    with patch.object(main_module, "GitHubExporter") as mock_gh_cls:
        mock_gh_cls.return_value = MagicMock()
        main_module.export_repos(
            platform="  GitHub  ",
            org_name="imageomics",
            spreadsheet_id="sheet123",
        )
        mock_gh_cls.assert_called_once()

def test_export_repos_unknown_platform_raises_value_error():
    with pytest.raises(ValueError, match="Unknown platform"):
        main_module.export_repos(
            platform="gitlab",
            org_name="imageomics",
            spreadsheet_id="sheet123",
        )


def test_export_repos_github_missing_org_name_raises_value_error(monkeypatch):
    monkeypatch.setattr(main_module, "GH_ORG_NAME", None)
    with pytest.raises(ValueError, match="GH_ORG_NAME"):
        main_module.export_repos(platform="github", spreadsheet_id="sheet123")


def test_export_repos_missing_spreadsheet_id_raises_value_error(monkeypatch):
    monkeypatch.setattr(main_module, "SPREADSHEET_ID", None)
    with pytest.raises(ValueError, match="SPREADSHEET_ID"):
        main_module.export_repos(platform="github", org_name="imageomics")


def test_export_repos_lists_all_missing_vars_together(monkeypatch):
    monkeypatch.setattr(main_module, "GH_ORG_NAME", None)
    monkeypatch.setattr(main_module, "SPREADSHEET_ID", None)
    with pytest.raises(ValueError) as exc_info:
        main_module.export_repos(platform="github")
    msg = str(exc_info.value)
    assert "GH_ORG_NAME" in msg
    assert "SPREADSHEET_ID" in msg


# _validate_required()

def test_validate_required_passes_when_all_present():
    # Should not raise
    main_module._validate_required({"A": "value", "B": "other"})


def test_validate_required_raises_listing_missing_names():
    with pytest.raises(ValueError) as exc_info:
        main_module._validate_required({"A": None, "B": "", "C": "present"})
    msg = str(exc_info.value)
    assert "A" in msg
    assert "B" in msg
    assert "C" not in msg


# create_parser() / parse_args()

def test_parser_requires_a_platform_subcommand():
    parser = main_module.create_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])


def test_parser_github_defaults():
    args = main_module.parse_args(["github"])
    assert args.platform == "github"
    assert args.org is None
    assert args.token is None
    assert args.repo_type is None
    assert args.spreadsheet_id is None
    assert args.sheet_name is None
    assert args.credentials_path is None
    assert args.error_mode is None
    assert args.error_log_path is None
    assert args.repos is None


def test_parser_github_accepts_all_flags():
    args = main_module.parse_args([
        "github",
        "--org", "imageomics",
        "--token", "tok123",
        "--repo-type", "forks",
        "--spreadsheet-id", "sheet123",
        "--sheet-name", "GH-Repos",
        "--credentials-path", "creds.json",
        "--error-mode", "log",
        "--error-log-path", "gh-errors.log",
    ])
    assert args.org == "imageomics"
    assert args.token == "tok123"
    assert args.repo_type == ["forks"]
    assert args.spreadsheet_id == "sheet123"
    assert args.sheet_name == "GH-Repos"
    assert args.credentials_path == "creds.json"
    assert args.error_mode == "log"
    assert args.error_log_path == "gh-errors.log"


def test_parser_huggingface_defaults():
    args = main_module.parse_args(["huggingface"])
    assert args.platform == "huggingface"
    assert args.org is None
    assert args.token is None
    assert args.repo_type is None
    assert args.error_mode is None
    assert args.error_log_path is None
    assert args.models is None
    assert args.datasets is None
    assert args.spaces is None


def test_parser_huggingface_accepts_all_flags():
    args = main_module.parse_args([
        "huggingface",
        "--org", "imageomics",
        "--token", "hf_tok",
        "--spreadsheet-id", "sheet123",
        "--sheet-name", "HF-Repos",
        "--credentials-path", "creds.json",
        "--error-mode", "console",
        "--error-log-path", "hf-errors.log",
    ])
    assert args.org == "imageomics"
    assert args.token == "hf_tok"
    assert args.spreadsheet_id == "sheet123"
    assert args.sheet_name == "HF-Repos"
    assert args.credentials_path == "creds.json"
    assert args.error_mode == "console"
    assert args.error_log_path == "hf-errors.log"


def test_parser_rejects_unknown_platform():
    parser = main_module.create_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["gitlab"])


def test_parser_version_flag_exits_cleanly(capsys):
    parser = main_module.create_parser()
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["--version"])
    assert exc_info.value.code == 0
    
    
def test_parser_huggingface_repo_type_flag():
    args = main_module.parse_args(["huggingface", "--repo-type", "model"])
    assert args.repo_type == ["model"]


def test_parser_huggingface_repo_type_accepts_multiple_values():
    args = main_module.parse_args(["huggingface", "--repo-type", "model", "dataset"])
    assert args.repo_type == ["model", "dataset"]


def test_parser_huggingface_repo_type_followed_by_other_flag():
    args = main_module.parse_args([
        "huggingface", "--repo-type", "model", "dataset", "--org", "imageomics",
    ])
    assert args.repo_type == ["model", "dataset"]
    assert args.org == "imageomics"


def test_parser_huggingface_repo_type_requires_a_value():
    with pytest.raises(SystemExit):
        main_module.parse_args(["huggingface", "--repo-type"])


def test_parser_github_repo_type_accepts_multiple_values():
    args = main_module.parse_args(["github", "--repo-type", "forks", "sources"])
    assert args.repo_type == ["forks", "sources"]


@patch.object(main_module, "GitHubExporter")
def test_export_repos_github_passes_list_repo_type_through(mock_gh_cls):
    mock_gh_cls.return_value = MagicMock()

    main_module.export_repos(
        platform="github",
        org_name="imageomics",
        spreadsheet_id="sheet123",
        repo_type=["forks", "sources"],
    )

    _, kwargs = mock_gh_cls.call_args
    assert kwargs["repo_type"] == ["forks", "sources"]


def test_main_invalid_github_repo_type_exits_with_message(monkeypatch):
    fake_args = main_module.create_parser().parse_args([
        "github", "--org", "imageomics", "--spreadsheet-id", "sheet123",
        "--repo-type", "forkz",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    with pytest.raises(SystemExit, match="Invalid repo_type"):
        main_module.main()


@patch.object(main_module, "HuggingFaceExporter")
def test_export_repos_huggingface_passes_list_repo_type_through(mock_hf_cls):
    mock_hf_cls.return_value = MagicMock()

    main_module.export_repos(
        platform="huggingface",
        org_name="imageomics",
        spreadsheet_id="sheet123",
        repo_type=["model", "dataset"],
    )

    _, kwargs = mock_hf_cls.call_args
    assert kwargs["repo_type"] == ["model", "dataset"]


def test_export_repos_huggingface_falls_back_to_env_repo_type(monkeypatch):
    monkeypatch.setattr(main_module, "HF_REPO_TYPE", "model,dataset")
    with patch.object(main_module, "HuggingFaceExporter") as mock_hf_cls:
        mock_hf_cls.return_value = MagicMock()

        main_module.export_repos(
            platform="huggingface",
            org_name="imageomics",
            spreadsheet_id="sheet123",
        )

        _, kwargs = mock_hf_cls.call_args
        assert kwargs["repo_type"] == "model,dataset"


# main()

@patch.object(main_module, "export_repos")
def test_main_calls_export_repos_with_parsed_args(mock_export_repos, monkeypatch):
    fake_args = main_module.create_parser().parse_args([
        "github", "--org", "imageomics", "--spreadsheet-id", "sheet123",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    main_module.main()

    mock_export_repos.assert_called_once()
    _, kwargs = mock_export_repos.call_args
    assert kwargs["platform"] == "github"
    assert kwargs["org_name"] == "imageomics"
    assert kwargs["spreadsheet_id"] == "sheet123"


@patch.object(main_module, "export_repos")
def test_main_raises_systemexit_on_value_error(mock_export_repos, monkeypatch):
    mock_export_repos.side_effect = ValueError("missing stuff")
    fake_args = main_module.create_parser().parse_args(["github"])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    with pytest.raises(SystemExit, match="missing stuff"):
        main_module.main()


@patch.object(main_module, "export_repos")
def test_main_huggingface_repo_type_defaults_to_none_when_not_passed(mock_export_repos, monkeypatch):
    """When --repo-type isn't passed on the huggingface subcommand, args.repo_type
    is None and main() forwards that through via getattr(..., None)."""
    fake_args = main_module.create_parser().parse_args([
        "huggingface", "--org", "imageomics", "--spreadsheet-id", "sheet123",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    main_module.main()

    _, kwargs = mock_export_repos.call_args
    assert kwargs["repo_type"] is None
    
    
@patch.object(main_module, "export_repos")
def test_main_huggingface_forwards_multiple_repo_types(mock_export_repos, monkeypatch):
    fake_args = main_module.create_parser().parse_args([
        "huggingface", "--org", "imageomics", "--spreadsheet-id", "sheet123",
        "--repo-type", "model", "dataset",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    main_module.main()

    _, kwargs = mock_export_repos.call_args
    assert kwargs["repo_type"] == ["model", "dataset"]


def test_main_invalid_huggingface_repo_type_exits_with_message(monkeypatch):
    fake_args = main_module.create_parser().parse_args([
        "huggingface", "--org", "imageomics", "--spreadsheet-id", "sheet123",
        "--repo-type", "models",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    with pytest.raises(SystemExit, match="Invalid repo_type"):
        main_module.main()
    
    
# error_mode / error_log_path: env-var fallback and CLI parsing

def test_export_repos_github_defaults_error_mode_from_env_when_not_passed(monkeypatch):
    monkeypatch.setattr(main_module, "ERROR_MODE", "log")
    monkeypatch.setattr(main_module, "ERROR_LOG_PATH", "env-errors.log")
    with patch.object(main_module, "GitHubExporter") as mock_gh_cls:
        mock_gh_cls.return_value = MagicMock()

        main_module.export_repos(
            platform="github",
            org_name="imageomics",
            spreadsheet_id="sheet123",
        )

        _, kwargs = mock_gh_cls.call_args
        assert kwargs["error_mode"] == "log"
        assert kwargs["error_log_path"] == "env-errors.log"


def test_export_repos_explicit_error_mode_overrides_env(monkeypatch):
    monkeypatch.setattr(main_module, "ERROR_MODE", "log")
    with patch.object(main_module, "GitHubExporter") as mock_gh_cls:
        mock_gh_cls.return_value = MagicMock()

        main_module.export_repos(
            platform="github",
            org_name="imageomics",
            spreadsheet_id="sheet123",
            error_mode="console",
        )

        _, kwargs = mock_gh_cls.call_args
        assert kwargs["error_mode"] == "console"


def test_parser_rejects_invalid_error_mode_choice():
    parser = main_module.create_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["github", "--error-mode", "bogus"])
        
def test_parser_accepts_error_mode_column():
    args = main_module.parse_args(["github", "--error-mode", "column"])
    assert args.error_mode == "column"
    
        
# repo_visibility

def test_parser_repo_visibility_defaults_to_none():
    assert main_module.parse_args(["github"]).repo_visibility is None
    assert main_module.parse_args(["huggingface"]).repo_visibility is None


def test_parser_github_repo_visibility_flag():
    args = main_module.parse_args(["github", "--repo-visibility", "private"])
    assert args.repo_visibility == "private"


def test_parser_huggingface_repo_visibility_flag():
    args = main_module.parse_args(["huggingface", "--repo-visibility", "public"])
    assert args.repo_visibility == "public"


@patch.object(main_module, "GitHubExporter")
def test_export_repos_github_passes_repo_visibility_through(mock_gh_cls):
    mock_gh_cls.return_value = MagicMock()

    main_module.export_repos(
        platform="github",
        org_name="imageomics",
        spreadsheet_id="sheet123",
        repo_visibility="private",
    )

    _, kwargs = mock_gh_cls.call_args
    assert kwargs["repo_visibility"] == "private"


def test_export_repos_github_falls_back_to_env_repo_visibility(monkeypatch):
    monkeypatch.setattr(main_module, "GH_REPO_VISIBILITY", "public")
    with patch.object(main_module, "GitHubExporter") as mock_gh_cls:
        mock_gh_cls.return_value = MagicMock()

        main_module.export_repos(
            platform="github",
            org_name="imageomics",
            spreadsheet_id="sheet123",
        )

        _, kwargs = mock_gh_cls.call_args
        assert kwargs["repo_visibility"] == "public"


def test_export_repos_huggingface_falls_back_to_env_repo_visibility(monkeypatch):
    monkeypatch.setattr(main_module, "HF_REPO_VISIBILITY", "private")
    with patch.object(main_module, "HuggingFaceExporter") as mock_hf_cls:
        mock_hf_cls.return_value = MagicMock()

        main_module.export_repos(
            platform="huggingface",
            org_name="imageomics",
            spreadsheet_id="sheet123",
        )

        _, kwargs = mock_hf_cls.call_args
        assert kwargs["repo_visibility"] == "private"


def test_main_invalid_repo_visibility_exits_with_message(monkeypatch):
    fake_args = main_module.create_parser().parse_args([
        "github", "--org", "imageomics", "--spreadsheet-id", "sheet123",
        "--repo-visibility", "secret",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    with pytest.raises(SystemExit, match="Invalid repo_visibility"):
        main_module.main()
    
# repo_list support (org OR repo list, exactly one)

def test_export_repos_github_repo_list_does_not_require_org(monkeypatch):
    monkeypatch.setattr(main_module, "GH_ORG_NAME", "env-org")  # must be ignored
    with patch.object(main_module, "GitHubExporter") as mock_gh_cls:
        mock_gh_cls.return_value = MagicMock()
        main_module.export_repos(
            platform="github",
            spreadsheet_id="sheet123",
            repo_list=["imageomics/a"],
        )
        _, kwargs = mock_gh_cls.call_args
        assert kwargs["org_name"] is None
        assert kwargs["repo_list"] == ["imageomics/a"]


def test_export_repos_huggingface_repo_list_does_not_require_org(monkeypatch):
    monkeypatch.setattr(main_module, "HF_ORG_NAME", None)
    with patch.object(main_module, "HuggingFaceExporter") as mock_hf_cls:
        mock_hf_cls.return_value = MagicMock()
        main_module.export_repos(
            platform="huggingface",
            spreadsheet_id="sheet123",
            repo_list={"model": ["imageomics/m"]},
        )
        _, kwargs = mock_hf_cls.call_args
        assert kwargs["org_name"] is None
        assert kwargs["repo_list"] == {"model": ["imageomics/m"]}


def test_export_repos_org_and_repo_list_together_raises():
    with pytest.raises(ValueError, match="not both"):
        main_module.export_repos(
            platform="github",
            org_name="imageomics",
            spreadsheet_id="sheet123",
            repo_list=["imageomics/a"],
        )


def test_export_repos_github_neither_org_nor_repo_list_mentions_both_options(monkeypatch):
    monkeypatch.setattr(main_module, "GH_ORG_NAME", None)
    with pytest.raises(ValueError, match="--repos"):
        main_module.export_repos(platform="github", spreadsheet_id="sheet123")


def test_export_repos_huggingface_neither_org_nor_repo_list_mentions_both_options(monkeypatch):
    monkeypatch.setattr(main_module, "HF_ORG_NAME", None)
    with pytest.raises(ValueError, match="--models"):
        main_module.export_repos(platform="huggingface", spreadsheet_id="sheet123")


def test_parser_github_accepts_repos():
    args = main_module.parse_args(["github", "--repos", "imageomics/a", "imageomics/b"])
    assert args.repos == ["imageomics/a", "imageomics/b"]


def test_parser_huggingface_accepts_models_datasets_spaces():
    args = main_module.parse_args([
        "huggingface",
        "--models", "imageomics/m",
        "--datasets", "imageomics/d1", "imageomics/d2",
        "--spaces", "imageomics/s",
    ])
    assert args.models == ["imageomics/m"]
    assert args.datasets == ["imageomics/d1", "imageomics/d2"]
    assert args.spaces == ["imageomics/s"]


def test_build_hf_repo_list_drops_empty_types_and_returns_none_when_empty():
    assert main_module._build_hf_repo_list(["a/m"], None, ["a/s"]) == {
        "models": ["a/m"], "spaces": ["a/s"],
    }
    assert main_module._build_hf_repo_list(None, None, None) is None


@patch.object(main_module, "export_repos")
def test_main_huggingface_builds_repo_list_dict(mock_export_repos, monkeypatch):
    fake_args = main_module.create_parser().parse_args([
        "huggingface", "--models", "imageomics/m", "--datasets", "imageomics/d",
        "--spreadsheet-id", "sheet123",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    main_module.main()

    _, kwargs = mock_export_repos.call_args
    assert kwargs["repo_list"] == {"models": ["imageomics/m"], "datasets": ["imageomics/d"]}


@patch.object(main_module, "export_repos")
def test_main_github_passes_repos_as_repo_list(mock_export_repos, monkeypatch):
    fake_args = main_module.create_parser().parse_args([
        "github", "--repos", "imageomics/a", "--spreadsheet-id", "sheet123",
    ])
    monkeypatch.setattr(main_module, "parse_args", lambda: fake_args)

    main_module.main()

    _, kwargs = mock_export_repos.call_args
    assert kwargs["repo_list"] == ["imageomics/a"]