"""
Integration tests for HuggingFaceExporter (src/repo_exporter/huggingface.py).

Mirrors the legacy hf_repo_exporter.py golden tests, but exercises the
class-based HuggingFaceExporter.get_repo_info() and its instance-method
helpers so the refactor into src/repo_exporter/ doesn't silently change
the exported data.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, mock_open, patch

import pytest

from repo_exporter import base as base_module
from repo_exporter.huggingface import HuggingFaceExporter

# Freeze "now" so the exported "Inactive" field is deterministic.
_FIXED_NOW = datetime(2026, 6, 12, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _freeze_base_now(monkeypatch):
    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return _FIXED_NOW.replace(tzinfo=None)
            return _FIXED_NOW.astimezone(tz)
    monkeypatch.setattr(base_module, "datetime", _FixedDateTime)


def make_exporter(**overrides) -> HuggingFaceExporter:
    defaults = dict(
        org_name="imageomics",
        spreadsheet_id="sheet123",
        sheet_name="HF-Repos",
        creds_path="fake.json",
        token=None,
    )
    defaults.update(overrides)
    return HuggingFaceExporter(**defaults)


class FakeAuthor:
    def __init__(self, user: str):
        self.user = user


class FakeCommit:
    def __init__(self, user: str):
        self.authors = [FakeAuthor(user)]


class FakeDiscussion:
    def __init__(self, *, is_pull_request: bool, status: str):
        self.is_pull_request = is_pull_request
        self.status = status


def make_mock_repo(
    *,
    repo_id="imageomics/cool-dataset",
    description="A cool research dataset",
    created_at=datetime(2022, 1, 1, tzinfo=timezone.utc),
    last_modified=datetime(2026, 1, 1, tzinfo=timezone.utc),
    private=False,
    likes=42,
    card_data=None,
    tags=None,
    doi_attr=None,
):
    repo = MagicMock()
    repo.id = repo_id
    repo.created_at = created_at
    repo.lastModified = last_modified
    repo.private = private
    repo.likes = likes
    repo.tags = tags if tags is not None else []
    repo.doi = doi_attr
    repo.license = None

    _card_data = card_data if card_data is not None else {"license": "mit", "description": description}
    repo.cardData = _card_data
    repo.card_data = _card_data

    return repo


def make_mock_api(
    *,
    commits=None,
    open_pr_count=1,
    associated_spaces=None,
    associated_models=None,
    repo=None,
):
    """Build a MagicMock that stands in for exporter.api."""
    api = MagicMock()

    # Newest commit first, oldest last — get_author uses commits[-1] for the
    # creator, so janedoe must be last. jsmith has strictly more commits than
    # janedoe to avoid tie-order ambiguity in Counter.most_common().
    api.list_repo_commits.return_value = commits if commits is not None else [
        FakeCommit("jsmith"),
        FakeCommit("jsmith"),
        FakeCommit("janedoe"),
    ]

    fake_prs = [FakeDiscussion(is_pull_request=True, status="open")] * open_pr_count
    api.get_repo_discussions.return_value = fake_prs

    api.list_spaces.return_value = (
        [MagicMock(id=s) for s in associated_spaces] if associated_spaces is not None else []
    )
    api.list_models.return_value = (
        [MagicMock(id=m) for m in associated_models] if associated_models is not None else []
    )
    
    if repo is not None:
        api.model_info.return_value = repo   
        api.dataset_info.return_value = repo 
        api.space_info.return_value = repo
        
    return api


FULL_README = """\
---
license: mit
---

# Cool Dataset

Homepage: https://example.org/cool-dataset
Repository: https://github.com/Imageomics/cool-dataset
Paper: https://arxiv.org/abs/1234.5678
"""

# get_repo_info golden tests

def test_get_repo_info_matches_expected_output():
    """Golden test: a fully-populated dataset repo should produce this exact row."""
    exporter = make_exporter()
    repo = make_mock_repo(
        card_data={
            "license": "mit",
            "description": "A cool research dataset",
            "tags": ["Computer-Vision", "Biology"],
        },
        tags=["dataset:imageomics/cool-data-source", "doi:10.57967/hf/1234567"]
    )
    exporter.api = make_mock_api(
        open_pr_count=2,
        associated_spaces=["imageomics/cool-space"],
        repo=repo,
    )

    with patch("repo_exporter.huggingface.hf_hub_download", return_value="/fake/README.md"), \
         patch("builtins.open", mock_open(read_data=FULL_README)):
        result = exporter.get_repo_info(repo, "dataset")

    expected = {
        "Repository Name": '=HYPERLINK("https://huggingface.co/datasets/imageomics/cool-dataset", "datasets/imageomics/cool-dataset")',
        "Repository Type": "dataset",
        "Description": "A cool research dataset",
        "Keywords": "Computer-Vision, Biology",
        "Date Created": "2022-01-01",
        "Last Updated": "2026-01-01",
        "Created By": "janedoe",
        "Top 4 Contributors/Curators": "jsmith, janedoe",
        "Likes": 42,
        "# of Open PRs": 2,
        "README": "Yes",
        "License": "mit",
        "Visibility": "Public",
        "Inactive": "No",
        "Homepage": '=HYPERLINK("https://example.org/cool-dataset", "https://example.org/cool-dataset")',
        "Repo": '=HYPERLINK("https://github.com/Imageomics/cool-dataset", "https://github.com/Imageomics/cool-dataset")',
        "Paper": '=HYPERLINK("https://arxiv.org/abs/1234.5678", "https://arxiv.org/abs/1234.5678")',
        "Associated Datasets": "imageomics/cool-data-source",
        "Associated Models": "No",
        "Associated Spaces": "imageomics/cool-space",
        "DOI": "10.57967/hf/1234567",
    }

    assert result == expected


def test_get_repo_info_minimal_repo_defaults_to_no_or_na():
    """A repo missing optional metadata/links should yield 'No'/'N/A' fallbacks.

    License comes out as "No" here: get_card_field() returns "N/A" when
    nothing matches CardData, and get_repo_info() now maps both "" and
    "N/A" to "No" so the Google Sheets red-column conditional formatting
    (which flags the literal "No") still catches a missing license.
    """
    exporter = make_exporter()
    repo = make_mock_repo(
        repo_id="imageomics/bare-repo",
        description=None,
        last_modified=datetime(2025, 12, 1, tzinfo=timezone.utc),
        private=True,
        likes=0,
        card_data={},
        tags=[],
        doi_attr=None,
    )
    exporter.api = make_mock_api(commits=[], open_pr_count=0, repo=repo)

    with patch("repo_exporter.huggingface.hf_hub_download", return_value="/fake/README.md"), \
         patch("builtins.open", mock_open(read_data="Just a plain readme with nothing special.")):
        result = exporter.get_repo_info(repo, "model")

    assert result["Repository Name"] == '=HYPERLINK("https://huggingface.co/imageomics/bare-repo", "imageomics/bare-repo")'
    assert result["Repository Type"] == "model"
    assert result["Description"] == "N/A"
    assert result["Keywords"] == "N/A"
    assert result["Date Created"] == "2022-01-01"
    assert result["Last Updated"] == "2025-12-01"
    assert result["Created By"] == "imageomics"
    assert result["Top 4 Contributors/Curators"] == "imageomics"
    assert result["Likes"] == 0
    assert result["# of Open PRs"] == 0
    assert result["README"] == "Yes"
    assert result["License"] == "No"
    assert result["Visibility"] == "Private"
    assert result["Inactive"] == "No"
    assert result["Homepage"] == "No"
    assert result["Repo"] == "No"
    assert result["Paper"] == "No"
    assert result["Associated Datasets"] == "No"
    assert result["Associated Models"] == "No"
    assert result["Associated Spaces"] == "No"
    assert result["DOI"] == "No"


def test_get_repo_info_space_type_and_inactive_repo():
    """Intermediate case: a Space repo type that is also inactive (last
    modified over a year ago). Keeps repo_type URL/display logic and
    Inactive isolated from the bare/minimal repo's edge cases."""
    exporter = make_exporter()
    repo = make_mock_repo(
        repo_id="imageomics/cool-space",
        description="A cool research demo",
        last_modified=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )
    exporter.api = make_mock_api(open_pr_count=0, repo=repo)

    with patch("repo_exporter.huggingface.hf_hub_download", return_value="/fake/README.md"), \
         patch("builtins.open", mock_open(read_data=FULL_README)):
        result = exporter.get_repo_info(repo, "space")

    assert result["Repository Name"] == '=HYPERLINK("https://huggingface.co/spaces/imageomics/cool-space", "spaces/imageomics/cool-space")'
    assert result["Repository Type"] == "space"
    assert result["Description"] == "A cool research demo"
    assert result["Keywords"] == "N/A"
    assert result["Date Created"] == "2022-01-01"
    assert result["Last Updated"] == "2024-01-01"
    assert result["Created By"] == "janedoe"
    assert result["Top 4 Contributors/Curators"] == "jsmith, janedoe"
    assert result["Likes"] == 42
    assert result["# of Open PRs"] == 0
    assert result["README"] == "Yes"
    assert result["License"] == "mit"
    assert result["Visibility"] == "Public"
    assert result["Inactive"] == "Yes"
    assert result["Homepage"] == '=HYPERLINK("https://example.org/cool-dataset", "https://example.org/cool-dataset")'
    assert result["Repo"] == '=HYPERLINK("https://github.com/Imageomics/cool-dataset", "https://github.com/Imageomics/cool-dataset")'
    assert result["Paper"] == '=HYPERLINK("https://arxiv.org/abs/1234.5678", "https://arxiv.org/abs/1234.5678")'
    assert result["Associated Datasets"] == "No"
    assert result["Associated Models"] == "No"
    assert result["Associated Spaces"] == "No"
    assert result["DOI"] == "No"


def test_get_repo_info_readme_download_failure_gives_no_readme():
    """If hf_hub_download raises, README/Homepage/Repo/Paper should all
    fall back to 'No' rather than crashing get_repo_info()."""
    exporter = make_exporter()
    repo = make_mock_repo(repo_id="imageomics/no-readme-repo")
    exporter.api = make_mock_api(open_pr_count=0, repo=repo)

    with patch("repo_exporter.huggingface.hf_hub_download", side_effect=Exception("404 Not Found")):
        result = exporter.get_repo_info(repo, "model")

    assert result["README"] == "No"
    assert result["Homepage"] == "No"
    assert result["Repo"] == "No"
    assert result["Paper"] == "No"


# get_doi / get_associated_datasets

def test_get_doi_prefers_direct_attribute():
    exporter = make_exporter()
    repo = make_mock_repo(doi_attr="doi:10.1234/abcd")
    assert exporter.get_doi(repo) == "10.1234/abcd"


def test_get_doi_falls_back_to_tags():
    exporter = make_exporter()
    repo = make_mock_repo(doi_attr=None, card_data={}, tags=["doi:10.5555/xyz"])
    assert exporter.get_doi(repo) == "10.5555/xyz"


def test_get_doi_returns_no_when_missing():
    exporter = make_exporter()
    repo = make_mock_repo(doi_attr=None, card_data={}, tags=[])
    assert exporter.get_doi(repo) == "No"


def test_get_associated_datasets_extracts_dataset_tags():
    exporter = make_exporter()
    repo = make_mock_repo(tags=["dataset:imageomics/data-a", "dataset:imageomics/data-b", "other-tag"])
    assert exporter.get_associated_datasets(repo) == "imageomics/data-a, imageomics/data-b"


def test_get_associated_datasets_returns_no_when_missing():
    exporter = make_exporter()
    repo = make_mock_repo(tags=[])
    assert exporter.get_associated_datasets(repo) == "No"
    
    
def test_get_repo_info_license_missing_metadata_maps_to_no():
    """Dedicated coverage for the License N/A -> "No" mapping in
    get_repo_info(), called out separately in PR review since it
    intentionally differs from the legacy exporter's "N/A" output."""
    exporter = make_exporter()
    repo = make_mock_repo(card_data={})  # no "license" key:  get_card_field() returns "N/A"
    exporter.api = make_mock_api(repo=repo)

    with patch("repo_exporter.huggingface.hf_hub_download", return_value="/fake/README.md"), \
         patch("builtins.open", mock_open(read_data="plain readme")):
        result = exporter.get_repo_info(repo, "model")

    assert result["License"] == "No"
   
    
# repo_type parsing / validation

ALL_TYPES = {"model", "dataset", "space"}


def test_parse_repo_types_none_defaults_to_all():
    assert HuggingFaceExporter._parse_repo_types(None) == ALL_TYPES


def test_parse_repo_types_all_expands_to_every_type():
    assert HuggingFaceExporter._parse_repo_types("all") == ALL_TYPES


def test_parse_repo_types_empty_string_defaults_to_all():
    assert HuggingFaceExporter._parse_repo_types("") == ALL_TYPES


def test_parse_repo_types_single_string():
    assert HuggingFaceExporter._parse_repo_types("model") == {"model"}


def test_parse_repo_types_list_of_types():
    assert HuggingFaceExporter._parse_repo_types(["model", "dataset"]) == {"model", "dataset"}


def test_parse_repo_types_comma_separated_string():
    assert HuggingFaceExporter._parse_repo_types("model,dataset") == {"model", "dataset"}


def test_parse_repo_types_comma_separated_inside_list():
    assert HuggingFaceExporter._parse_repo_types(["model,space"]) == {"model", "space"}


def test_parse_repo_types_ignores_case_whitespace_and_trailing_comma():
    assert HuggingFaceExporter._parse_repo_types(" Model , DATASET,") == {"model", "dataset"}


def test_parse_repo_types_duplicates_collapse():
    assert HuggingFaceExporter._parse_repo_types(["model", "model"]) == {"model"}


def test_parse_repo_types_all_mixed_with_other_types_expands_to_all():
    assert HuggingFaceExporter._parse_repo_types(["all", "model"]) == ALL_TYPES


def test_parse_repo_types_invalid_value_mixed_with_valid_raises():
    with pytest.raises(ValueError, match="foo"):
        HuggingFaceExporter._parse_repo_types(["model", "foo"])


def test_parse_repo_types_reports_every_invalid_value():
    with pytest.raises(ValueError) as exc_info:
        HuggingFaceExporter._parse_repo_types(["bad", "worse", "model"])
    msg = str(exc_info.value)
    assert "bad" in msg
    assert "worse" in msg


def test_init_defaults_repo_types_to_all():
    assert make_exporter().repo_types == ALL_TYPES


def test_init_accepts_multiple_repo_types():
    exporter = make_exporter(repo_type=["model", "dataset"])
    assert exporter.repo_types == {"model", "dataset"}


def test_init_invalid_repo_type_raises_value_error():
    with pytest.raises(ValueError, match="Invalid repo_type"):
        make_exporter(repo_type="models")


# fetch_repos() filtering

def _exporter_with_fake_listings(repo_type):
    exporter = make_exporter(repo_type=repo_type)
    exporter.api = MagicMock()
    exporter.api.list_models.return_value = [MagicMock(id="imageomics/m1")]
    exporter.api.list_datasets.return_value = [MagicMock(id="imageomics/d1")]
    exporter.api.list_spaces.return_value = [MagicMock(id="imageomics/s1")]
    return exporter


@pytest.mark.parametrize(
    "repo_type, expected_types",
    [
        (None, ["model", "dataset", "space"]),
        ("all", ["model", "dataset", "space"]),
        ("model", ["model"]),
        ("dataset", ["dataset"]),
        ("space", ["space"]),
        (["model", "dataset"], ["model", "dataset"]),
        (["model", "space"], ["model", "space"]),
        (["dataset", "space"], ["dataset", "space"]),
        ("model,dataset", ["model", "dataset"]),
    ],
)


def test_fetch_repos_returns_only_requested_types(repo_type, expected_types):
    exporter = _exporter_with_fake_listings(repo_type)

    repos = exporter.fetch_repos()

    assert [label for _, label in repos] == expected_types


def test_fetch_repos_multiple_types_skips_the_unrequested_list_call():
    exporter = _exporter_with_fake_listings(["model", "dataset"])

    exporter.fetch_repos()

    exporter.api.list_models.assert_called_once_with(author="imageomics")
    exporter.api.list_datasets.assert_called_once_with(author="imageomics")
    exporter.api.list_spaces.assert_not_called()


def test_fetch_repos_single_type_only_calls_that_list_method():
    exporter = _exporter_with_fake_listings("space")

    exporter.fetch_repos()

    exporter.api.list_spaces.assert_called_once_with(author="imageomics")
    exporter.api.list_models.assert_not_called()
    exporter.api.list_datasets.assert_not_called()
    
def test_init_accepts_repo_visibility():
    assert make_exporter(repo_visibility="public").repo_visibility == "public"
    
    
# get_keywords

def test_get_keywords_joins_card_tags_and_keeps_case():
    exporter = make_exporter()
    repo = make_mock_repo(card_data={"tags": ["Computer-Vision", "Biology"]})
    assert exporter.get_keywords(repo) == "Computer-Vision, Biology"


def test_get_keywords_ignores_auto_added_repo_tags():
    exporter = make_exporter()
    repo = make_mock_repo(
        card_data={"tags": ["biology"]},
        tags=["license:mit", "dataset:imageomics/data-a", "region:us"],
    )
    assert exporter.get_keywords(repo) == "biology"


def test_get_keywords_accepts_a_single_string_tag():
    exporter = make_exporter()
    repo = make_mock_repo(card_data={"tags": "biology"})
    assert exporter.get_keywords(repo) == "biology"


def test_get_keywords_returns_na_when_no_card_tags():
    exporter = make_exporter()
    repo = make_mock_repo(card_data={})
    assert exporter.get_keywords(repo) == "N/A"


# _error_repo_name

def test_error_repo_name_builds_hyperlink_for_model():
    exporter = make_exporter()
    repo_summary = MagicMock(id="imageomics/cool-model")

    result = exporter._error_repo_name((repo_summary, "model"))

    assert result == '=HYPERLINK("https://huggingface.co/imageomics/cool-model", "imageomics/cool-model")'


def test_error_repo_name_builds_hyperlink_for_dataset():
    exporter = make_exporter()
    repo_summary = MagicMock(id="imageomics/cool-dataset")

    result = exporter._error_repo_name((repo_summary, "dataset"))

    assert result == (
        '=HYPERLINK("https://huggingface.co/datasets/imageomics/cool-dataset", '
        '"datasets/imageomics/cool-dataset")'
    )


def test_error_repo_name_builds_hyperlink_for_space():
    exporter = make_exporter()
    repo_summary = MagicMock(id="imageomics/cool-space")

    result = exporter._error_repo_name((repo_summary, "space"))

    assert result == (
        '=HYPERLINK("https://huggingface.co/spaces/imageomics/cool-space", '
        '"spaces/imageomics/cool-space")'
    )
    

# _repo_label / _repo_log_id

def test_repo_log_id_does_not_repeat_org_name():
    exporter = make_exporter()
    summary = MagicMock(id="imageomics/shared")

    assert exporter._repo_log_id((summary, "model")) == "imageomics/shared"


def test_repo_log_id_distinguishes_model_dataset_and_space_with_same_id():
    exporter = make_exporter()
    summary = MagicMock(id="imageomics/shared")

    assert exporter._repo_log_id((summary, "model")) == "imageomics/shared"
    assert exporter._repo_log_id((summary, "dataset")) == "datasets/imageomics/shared"
    assert exporter._repo_log_id((summary, "space")) == "spaces/imageomics/shared"


def test_repo_label_includes_type_prefix():
    exporter = make_exporter()
    summary = MagicMock(id="imageomics/shared")

    assert exporter._repo_label((summary, "dataset")) == "/datasets/imageomics/shared"
    

def test_error_mode_log_writes_distinct_lines_for_same_id_across_types(tmp_path):
    log_path = tmp_path / "errors.log"
    exporter = make_exporter(error_mode="log", error_log_path=str(log_path))
    summary = MagicMock(id="imageomics/shared")
    exporter.fetch_repos = MagicMock(return_value=[
        (summary, "model"),
        (summary, "dataset"),
        (summary, "space"),
    ])
    exporter.get_repo_info = MagicMock(side_effect=RuntimeError("boom"))
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    lines = log_path.read_text().splitlines()
    ids = [line.split("] ", 1)[1].split(" - ", 1)[0] for line in lines]
    assert ids == [
        "imageomics/shared",
        "datasets/imageomics/shared",
        "spaces/imageomics/shared",
    ]
    assert not any("imageomics/imageomics" in line for line in lines)


# error_mode / error_log_path forwarding

def test_huggingface_exporter_forwards_error_mode_and_log_path():
    exporter = make_exporter(error_mode="log", error_log_path="custom-hf.log")
    assert exporter.error_mode == "log"
    assert exporter.error_log_path == "custom-hf.log"


def test_huggingface_exporter_defaults_error_mode_to_console():
    exporter = make_exporter()
    assert exporter.error_mode == "console"
    assert exporter.error_log_path == "repo_exporter_errors.log"
    
# repo_list support

def test_normalize_repo_list_accepts_plural_keys_and_dedupes():
    result = HuggingFaceExporter._normalize_repo_list({
        "models": ["imageomics/m", "imageomics/m"],
        "datasets": "imageomics/d",
    })
    assert result == {"model": ["imageomics/m"], "dataset": ["imageomics/d"], "space": []}

def test_normalize_repo_list_singular_and_plural_keys_are_equivalent():
    singular = HuggingFaceExporter._normalize_repo_list(
        {"model": ["imageomics/m"], "dataset": ["imageomics/d"], "space": ["imageomics/s"]}
    )
    plural = HuggingFaceExporter._normalize_repo_list(
        {"models": ["imageomics/m"], "datasets": ["imageomics/d"], "spaces": ["imageomics/s"]}
    )
    assert singular == plural
    
def test_init_rejects_unknown_repo_list_key():
    with pytest.raises(ValueError, match="Unknown Hugging Face repo type"):
        make_exporter(org_name=None, repo_list={"widgets": ["imageomics/w"]})


def test_init_rejects_malformed_repo_list_id():
    with pytest.raises(ValueError, match="owner/name"):
        make_exporter(org_name=None, repo_list={"model": ["no-slash"]})


def test_fetch_repos_with_repo_list_returns_typed_tuples_without_listing_org():
    exporter = make_exporter(org_name=None)
    exporter.api = MagicMock()

    result = exporter.fetch_repos({"models": ["imageomics/m"], "datasets": ["imageomics/d"]})

    assert [(repo.id, repo_type) for repo, repo_type in result] == [
        ("imageomics/m", "model"),
        ("imageomics/d", "dataset"),
    ]
    exporter.api.list_models.assert_not_called()


def test_fetch_repos_without_org_or_repo_list_raises():
    exporter = make_exporter(org_name=None)
    with pytest.raises(RuntimeError, match="org name or a repo list"):
        exporter.fetch_repos()