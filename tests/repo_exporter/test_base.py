"""
Unit tests for BaseExporter shared logic (base.py).

Static helpers are tested directly on the class. Non-abstract instance
methods (_build_batch_body, _apply_conditional_formatting, run) can't be
exercised on BaseExporter itself since it's an ABC, so GitHubExporter is
used as the concrete test vehicle for those -- only base.py behavior is
under test here, not GitHubExporter-specific logic (that's in test_github.py).
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pandas as pd
import pytest

from repo_exporter.base import BaseExporter
from repo_exporter.github import GitHubExporter
from types import SimpleNamespace


def make_exporter() -> GitHubExporter:
    return GitHubExporter(
        org_name="imageomics",
        spreadsheet_id="sheet123",
        sheet_name="GH-Repos",
        creds_path="fake.json",
        token=None,
    )


# is_inactive

def test_is_inactive_true_for_old_aware_datetime():
    old = datetime.now(timezone.utc) - timedelta(days=400)
    assert BaseExporter.is_inactive(old) == "Yes"


def test_is_inactive_false_for_recent_aware_datetime():
    recent = datetime.now(timezone.utc) - timedelta(days=10)
    assert BaseExporter.is_inactive(recent) == "No"


def test_is_inactive_handles_naive_datetime():
    naive_old = datetime.now() - timedelta(days=400)
    assert BaseExporter.is_inactive(naive_old) == "Yes"


def test_is_inactive_none_returns_na():
    assert BaseExporter.is_inactive(None) == "N/A"


def test_is_inactive_boundary_exactly_one_year_is_inactive():
    # "< one_year_ago" means exactly 365 days ago should already read as inactive
    # once fractional seconds from test execution are taken into account.
    exactly_one_year_ago = datetime.now(timezone.utc) - timedelta(days=365, seconds=1)
    assert BaseExporter.is_inactive(exactly_one_year_ago) == "Yes"


# extract_display_name

def test_extract_display_name_from_hyperlink_formula():
    val = '=HYPERLINK("https://github.com/Imageomics/my-repo", "my-repo")'
    assert BaseExporter.extract_display_name(val) == "my-repo"


def test_extract_display_name_plain_string_passthrough():
    assert BaseExporter.extract_display_name("just-a-name") == "just-a-name"


def test_extract_display_name_hf_style_hyperlink():
    val = '=HYPERLINK("https://huggingface.co/datasets/imageomics/cool", "datasets/imageomics/cool")'
    assert BaseExporter.extract_display_name(val) == "datasets/imageomics/cool"


# ensure_string_value

def test_ensure_string_value_none_returns_empty_string():
  
    assert BaseExporter.ensure_string_value(None) == ""

def test_ensure_string_value_list_joins_with_comma():
    assert BaseExporter.ensure_string_value(["a", "b", "c"]) == "a, b, c"


def test_ensure_string_value_dict_stringifies():
    assert BaseExporter.ensure_string_value({"a": 1}) == "{'a': 1}"


def test_ensure_string_value_passes_through_ints_and_strings():
    assert BaseExporter.ensure_string_value(5) == "5"
    assert BaseExporter.ensure_string_value("hello") == "hello"


# get_column_index

def test_get_column_index_found_and_missing():
    exporter = make_exporter()
    header = ["Repository Name", "Stars", "License"]
    assert exporter.get_column_index(header, "Stars") == 1
    assert exporter.get_column_index(header, "Nonexistent") is None


# _sync_new_columns

def test_sync_new_columns_no_new_columns_returns_header_unchanged():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.col_count = 2
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([{"Repository Name": "r", "Stars": 5}])

    result = exporter._sync_new_columns(sheet, df, header)

    assert result == header
    sheet.update.assert_not_called()
    sheet.add_cols.assert_not_called()


def test_sync_new_columns_appends_single_new_column():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.col_count = 10
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([{"Repository Name": "r", "Stars": 5, "License": "MIT"}])

    result = exporter._sync_new_columns(sheet, df, header)

    assert result == ["Repository Name", "Stars", "License"]
    _, kwargs = sheet.update.call_args
    assert kwargs["values"] == [["License"]]
    assert kwargs["range_name"] == "C2:C2"  # 3rd column, header row 2


def test_sync_new_columns_appends_multiple_new_columns_in_order():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.col_count = 10
    header = ["Repository Name"]
    df = pd.DataFrame([{"Repository Name": "r", "Stars": 5, "License": "MIT"}])

    result = exporter._sync_new_columns(sheet, df, header)

    assert result == ["Repository Name", "Stars", "License"]
    _, kwargs = sheet.update.call_args
    assert kwargs["values"] == [["Stars", "License"]]
    assert kwargs["range_name"] == "B2:C2"


def test_sync_new_columns_expands_sheet_when_col_count_insufficient():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.col_count = 2  # only enough room for the existing header
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([{"Repository Name": "r", "Stars": 5, "License": "MIT"}])

    exporter._sync_new_columns(sheet, df, header)

    sheet.add_cols.assert_called_once_with(1)  # 3 required - 2 existing


def test_sync_new_columns_does_not_expand_sheet_when_col_count_sufficient():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.col_count = 10
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([{"Repository Name": "r", "Stars": 5, "License": "MIT"}])

    exporter._sync_new_columns(sheet, df, header)

    sheet.add_cols.assert_not_called()


# _build_batch_body

def test_build_batch_body_updates_existing_row():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    # Row 0 = title row, row 1 = header row -> data starts at index 2 (HEADER_ROW_INDEX)
    sheet.get_all_values.return_value = [
        ["Imageomics GH Repos"],
        ["Repository Name", "Stars"],
        ['=HYPERLINK("u", "existing-repo")', "3"],
    ]
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([
        {"Repository Name": '=HYPERLINK("u", "existing-repo")', "Stars": 8},
    ])

    batch_body, existing = exporter._build_batch_body(sheet, df, header)

     # one update per column
    assert len(batch_body) == 2 
    # no new row appended
    assert len(existing) == 3  
    ranges = [item["range"] for item in batch_body]
    # Stars column, row 3 (1-indexed)
    assert any("B3" in r for r in ranges) 
    sheet.get_all_values.assert_called_once_with(value_render_option="FORMULA")


def test_build_batch_body_appends_new_row_for_unseen_repo():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [
        ["Imageomics GH Repos"],
        ["Repository Name", "Stars"],
    ]
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([
        {"Repository Name": '=HYPERLINK("u", "new-repo")', "Stars": 5},
    ])

    batch_body, existing = exporter._build_batch_body(sheet, df, header)

    assert len(batch_body) == 2
     # blank row appended for the new repo
    assert len(existing) == 3 


def test_build_batch_body_raises_when_repository_name_column_missing():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [["title"], ["Stars"]]
    header = ["Stars"]
    df = pd.DataFrame([{"Stars": 5}])

    with pytest.raises(ValueError, match="Repository Name"):
        exporter._build_batch_body(sheet, df, header)


def test_build_batch_body_skips_columns_not_in_df():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [["title"], ["Repository Name", "Stars", "License"]]
    header = ["Repository Name", "Stars", "License"]
    df = pd.DataFrame([{"Repository Name": '=HYPERLINK("u", "r")', "Stars": 5}])

    batch_body, _ = exporter._build_batch_body(sheet, df, header)

    # Only Repository Name + Stars should produce cells, not License (absent from df)
    assert len(batch_body) == 2
    

# _write_batch

def test_write_batch_calls_values_batch_update():
    exporter = make_exporter()
    sheet = MagicMock()
    batch_body = [{"range": "A1", "majorDimension": "ROWS", "values": [["x"]]}]

    exporter._write_batch(sheet, batch_body)

    sheet.spreadsheet.values_batch_update.assert_called_once_with(
        body={"value_input_option": "USER_ENTERED", "data": batch_body}
    )
    

# _normalize_color

def test_normalize_color_fills_missing_channels_as_zero():
    assert BaseExporter._normalize_color({"red": 1}) == {"red": 1, "green": 0, "blue": 0}

def test_normalize_color_leaves_full_color_unchanged():
    color = {"red": 1, "green": 0.5, "blue": 0.5}
    assert BaseExporter._normalize_color(color) == color

def test_normalize_color_equal_after_normalizing_partial_and_full():
    partial = {"green": 0.5}
    full = {"red": 0, "green": 0.5, "blue": 0}
    assert BaseExporter._normalize_color(partial) == BaseExporter._normalize_color(full)


# ensure_string_value: formula injection guard

def test_ensure_string_value_escapes_leading_equals():
    assert BaseExporter.ensure_string_value("=cmd|' /C calc'!A1") == "'=cmd|' /C calc'!A1"


def test_ensure_string_value_does_not_escape_hyperlink_formula():
    val = '=HYPERLINK("https://github.com/Imageomics/repo", "repo")'
    assert BaseExporter.ensure_string_value(val) == val


def test_ensure_string_value_hyperlink_case_insensitive():
    val = '=hyperlink("https://github.com/Imageomics/repo", "repo")'
    assert BaseExporter.ensure_string_value(val) == val


def test_ensure_string_value_list_with_leading_equals_is_escaped():
    # join happens first, then the injection guard checks the joined string
    assert BaseExporter.ensure_string_value(["=SUM(A1:A2)", "b"]) == "'=SUM(A1:A2), b"


# _build_conditional_rule

def test_build_conditional_rule_shape():
    exporter = make_exporter()
    rule = exporter._build_conditional_rule(
        sheet_id=42, col_index=1, end_row=5, color={"red": 1, "green": 0, "blue": 0}
    )

    assert rule["ranges"][0]["sheetId"] == 42
    assert rule["ranges"][0]["startRowIndex"] == 2  # HEADER_ROW_INDEX
    assert rule["ranges"][0]["endRowIndex"] == 5
    assert rule["ranges"][0]["startColumnIndex"] == 1
    assert rule["ranges"][0]["endColumnIndex"] == 2
    assert rule["booleanRule"]["condition"]["type"] == "TEXT_EQ"
    assert rule["booleanRule"]["condition"]["values"] == [{"userEnteredValue": "No"}]
    assert rule["booleanRule"]["format"]["backgroundColor"] == {"red": 1, "green": 0, "blue": 0}


# _apply_conditional_formatting (diff-based): replaces the two old add-only tests

def _metadata_with_rules(sheet_id, rules):
    """Build a fake fetch_sheet_metadata() response with given (col_index, color, end_row) rules."""
    conditional_formats = []
    for col_index, color, end_row in rules:
        conditional_formats.append({
            "ranges": [{
                "sheetId": sheet_id,
                "startRowIndex": 2,
                "endRowIndex": end_row,
                "startColumnIndex": col_index,
                "endColumnIndex": col_index + 1,
            }],
            "booleanRule": {
                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": "No"}]},
                "format": {"backgroundColor": color},
            },
        })
    return {"sheets": [{"properties": {"sheetId": sheet_id}, "conditionalFormats": conditional_formats}]}


def test_apply_conditional_formatting_adds_rules_when_none_exist():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(42, [])
    header = ["Repository Name", "README", "License", "DOI for GitHub Repo"]
    df = pd.DataFrame([{"Repository Name": "r", "README": "No"}])
    end_row = 2 + len(df)
    
    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns={"README", "License"},
        secondary_columns={"DOI for GitHub Repo"},
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    sheet.spreadsheet.batch_update.assert_called_once()
    requests = sheet.spreadsheet.batch_update.call_args[0][0]["requests"]
    assert len(requests) == 3
    assert all("addConditionalFormatRule" in r for r in requests)


def test_apply_conditional_formatting_skips_missing_columns():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(42, [])
    header = ["Repository Name"]
    df = pd.DataFrame([{"Repository Name": "r"}])
    end_row = 2 + len(df)

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns={"Nonexistent"},
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    sheet.spreadsheet.batch_update.assert_not_called()


def test_apply_conditional_formatting_noop_when_rule_already_correct():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "README"]
    df = pd.DataFrame([{"Repository Name": "r", "README": "No"}])
    end_row = 2 + len(df)  # HEADER_ROW_INDEX + len(df)
    color = {"red": 1, "green": 0.5, "blue": 0.5}

    # An existing rule that already exactly matches what would be desired
    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(
        42, [(1, color, end_row)]
    )

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns={"README"},
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    sheet.spreadsheet.batch_update.assert_not_called()


def test_apply_conditional_formatting_updates_stale_rule_in_place():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "README"]
    df = pd.DataFrame([{"Repository Name": "r", "README": "No"}])
    end_row = 2 + len(df)

    # Existing rule has a stale endRowIndex (as if fewer rows existed before)
    stale_color = {"red": 1, "green": 0.5, "blue": 0.5}
    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(
        42, [(1, stale_color, end_row + 5)]
    )

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns={"README"},
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    requests = sheet.spreadsheet.batch_update.call_args[0][0]["requests"]
    assert len(requests) == 1
    assert "updateConditionalFormatRule" in requests[0]
    assert requests[0]["updateConditionalFormatRule"]["index"] == 0


def test_apply_conditional_formatting_deletes_stale_column_rule():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "README", "License"]
    df = pd.DataFrame([{"Repository Name": "r", "README": "No"}])
    end_row = 2 + len(df)

    # An existing rule on the "License" column (index 2), which is no longer desired
    old_color = {"red": 1, "green": 0.5, "blue": 0.5}
    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(
        42, [(2, old_color, end_row)]
    )

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns=set(),          # License no longer in red_columns
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    requests = sheet.spreadsheet.batch_update.call_args[0][0]["requests"]
    assert len(requests) == 1
    assert "deleteConditionalFormatRule" in requests[0]
    assert requests[0]["deleteConditionalFormatRule"]["index"] == 0


def _unmanaged_rule(sheet_id, col_index, condition_type="TEXT_EQ", value="Yes", start_row=2):
    """Build a conditionalFormats entry that does NOT match the exporter's signature."""
    return {
        "ranges": [{
            "sheetId": sheet_id,
            "startRowIndex": start_row,
            "endRowIndex": start_row + 5,
            "startColumnIndex": col_index,
            "endColumnIndex": col_index + 1,
        }],
        "booleanRule": {
            "condition": {"type": condition_type, "values": [{"userEnteredValue": value}]},
            "format": {"backgroundColor": {"red": 0, "green": 1, "blue": 0}},
        },
    }


def test_apply_conditional_formatting_ignores_unmanaged_rule_different_condition():
    """A manually-added rule with a different condition type on a desired
    column should be left alone -- the exporter should ADD its own rule
    alongside it, not touch or delete the existing one."""
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "README"]
    df = pd.DataFrame([{"Repository Name": "r", "README": "No"}])
    end_row = 2 + len(df)

    metadata = {"sheets": [{
        "properties": {"sheetId": 42},
        "conditionalFormats": [_unmanaged_rule(42, col_index=1, condition_type="TEXT_CONTAINS", value="foo")],
    }]}
    sheet.spreadsheet.fetch_sheet_metadata.return_value = metadata

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns={"README"},
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    requests = sheet.spreadsheet.batch_update.call_args[0][0]["requests"]
    assert len(requests) == 1
    assert "addConditionalFormatRule" in requests[0]  # exporter's own rule added, not an update/delete


def test_apply_conditional_formatting_ignores_unmanaged_rule_on_undesired_column():
    """A manually-added rule on a column the exporter doesn't manage at all
    should never be queued for deletion."""
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "README", "Notes"]
    df = pd.DataFrame([{"Repository Name": "r", "README": "No"}])
    end_row = 2 + len(df)

    metadata = {"sheets": [{
        "properties": {"sheetId": 42},
        "conditionalFormats": [_unmanaged_rule(42, col_index=2, condition_type="TEXT_EQ", value="Yes")],
    }]}
    sheet.spreadsheet.fetch_sheet_metadata.return_value = metadata

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns={"README"},
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    requests = sheet.spreadsheet.batch_update.call_args[0][0]["requests"]
    # Only the README add should happen; the "Notes" column rule must not be deleted
    assert len(requests) == 1
    assert "addConditionalFormatRule" in requests[0]
    assert not any("deleteConditionalFormatRule" in r for r in requests)


def test_apply_conditional_formatting_ignores_rule_starting_at_wrong_row():
    """A rule that matches condition/value but starts at a different row
    (e.g. someone formatted the header row itself) should not be managed."""
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "README"]
    df = pd.DataFrame([{"Repository Name": "r", "README": "No"}])
    end_row = 2 + len(df)

    metadata = {"sheets": [{
        "properties": {"sheetId": 42},
        "conditionalFormats": [_unmanaged_rule(42, col_index=1, condition_type="TEXT_EQ", value="No", start_row=0)],
    }]}
    sheet.spreadsheet.fetch_sheet_metadata.return_value = metadata

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns={"README"},
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    requests = sheet.spreadsheet.batch_update.call_args[0][0]["requests"]
    assert len(requests) == 1
    assert "addConditionalFormatRule" in requests[0]
    
    
def test_apply_conditional_formatting_treats_omitted_zero_channels_as_equal():
    """Regression test: API responses that omit zero-valued color channels
    should still compare equal via _normalize_color, producing no spurious update."""
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "DOI for GitHub Repo"]
    df = pd.DataFrame([{"Repository Name": "r", "DOI for GitHub Repo": "No"}])
    end_row = 2 + len(df)

    # secondary_color has a zero blue channel that the API omits in its response
    secondary_color = {"red": 1, "green": 0.8, "blue": 0}
    api_returned_color = {"red": 1, "green": 0.8}  # blue omitted

    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(
        42, [(1, api_returned_color, end_row)]
    )

    exporter._apply_conditional_formatting(
        sheet, header, end_row,
        red_columns=set(),
        secondary_columns={"DOI for GitHub Repo"},
        secondary_color=secondary_color,
    )

    sheet.spreadsheet.batch_update.assert_not_called()
    

def test_apply_conditional_formatting_uses_total_rows_not_df_len():
    """Regression: a partial run (fewer rows in df than exist in the sheet)
    must size the range to the sheet's real row count, not len(df)."""
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.id = 42
    header = ["Repository Name", "README"]
    # Sheet has 20 data rows total, but this run only touched 5
    sheet_total_rows = 2 + 20  # HEADER_ROW_INDEX + full sheet data rows
    color = {"red": 1, "green": 0.5, "blue": 0.5}

    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(
        42, [(1, color, sheet_total_rows)]  # rule already correctly sized to the full sheet
    )

    exporter._apply_conditional_formatting(
        sheet, header, sheet_total_rows,
        red_columns={"README"},
        secondary_columns=set(),
        secondary_color={"red": 1, "green": 0.8, "blue": 0.4},
    )

    # Should be a no-op: the rule already matches the sheet's full row count
    sheet.spreadsheet.batch_update.assert_not_called()


# _is_managed_rule

def test_is_managed_rule_true_for_exporter_signature():
    rule = BaseExporter._build_conditional_rule(sheet_id=42, col_index=1, end_row=5, color={"red": 1})
    assert BaseExporter._is_managed_rule(rule) is True


def test_is_managed_rule_false_for_wrong_condition_type():
    rule = _unmanaged_rule(42, col_index=1, condition_type="TEXT_CONTAINS", value="No")
    assert BaseExporter._is_managed_rule(rule) is False


def test_is_managed_rule_false_for_wrong_value():
    rule = _unmanaged_rule(42, col_index=1, condition_type="TEXT_EQ", value="Yes")
    assert BaseExporter._is_managed_rule(rule) is False


def test_is_managed_rule_false_for_wrong_start_row():
    rule = _unmanaged_rule(42, col_index=1, condition_type="TEXT_EQ", value="No", start_row=0)
    assert BaseExporter._is_managed_rule(rule) is False
    
    
def test_update_google_sheet_filtered_refresh_does_not_shrink_formatting_range():
    """Regression test: refreshing a subset of repos must size formatting
    rules from the whole sheet, not from the filtered DataFrame."""
    exporter = make_exporter()
    header = ["Repository Name", "README"]
    sheet = MagicMock()
    sheet.id = 123
    sheet.title = "GH-Repos"
    sheet.col_count = 10
    sheet.row_values.return_value = header
    # 2 header rows + 10 existing repos
    sheet.get_all_values.return_value = (
        [["title", ""], header]
        + [[f"repo{i}", "Yes"] for i in range(10)]
    )
    sheet.spreadsheet.fetch_sheet_metadata.return_value = {"sheets": []}
    exporter._get_sheet = MagicMock(return_value=sheet)

    # Filtered refresh: only one repo in the DataFrame
    df = pd.DataFrame([{"Repository Name": "repo3", "README": "No"}])

    exporter.update_google_sheet(df)

    requests = sheet.spreadsheet.batch_update.call_args[0][0]["requests"]
    rules = [r["addConditionalFormatRule"]["rule"] for r in requests
             if "addConditionalFormatRule" in r]
    assert rules, "expected at least one formatting rule"
    for rule in rules:
        assert rule["ranges"][0]["endRowIndex"] == 12  # 2 header + 10 data rows
    
    
def test_update_google_sheet_filtered_refresh_keeps_existing_full_range_rules():
    """Regression test: a full export leaves rules spanning every row; a later
    filtered refresh must leave them untouched instead of shrinking them."""
    exporter = make_exporter()
    header = ["Repository Name", "README"]
    sheet = MagicMock()
    sheet.id = 123
    sheet.title = "GH-Repos"
    sheet.col_count = 10
    sheet.row_values.return_value = header
    # 2 header rows + 10 existing repos
    sheet.get_all_values.return_value = (
        [["title", ""], header]
        + [[f"repo{i}", "Yes"] for i in range(10)]
    )
    # Rule left behind by an earlier full export: README column, rows 2..12
    sheet.spreadsheet.fetch_sheet_metadata.return_value = _metadata_with_rules(
        123, [(1, {"red": 1, "green": 0.5, "blue": 0.5}, 12)]
    )
    exporter._get_sheet = MagicMock(return_value=sheet)

    df = pd.DataFrame([{"Repository Name": "repo3", "README": "No"}])

    exporter.update_google_sheet(df)

    sheet.spreadsheet.batch_update.assert_not_called()
     
        
# run() orchestration

def test_run_writes_sorted_dataframe_and_reports_success(capsys):
    exporter = make_exporter()
    exporter.fetch_repos = MagicMock(return_value=["repo-b", "repo-a"])
    exporter.get_repo_info = MagicMock(side_effect=[
        {"Repository Name": "zzz-repo"},
        {"Repository Name": "aaa-repo"},
    ])
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter.update_google_sheet.assert_called_once()
    written_df = exporter.update_google_sheet.call_args[0][0]
    assert list(written_df["Repository Name"]) == ["aaa-repo", "zzz-repo"]

    out = capsys.readouterr().out
    assert "Finished fetching info for 2 repositories" in out


def test_run_skips_repo_that_raises_and_continues(capsys):
    exporter = make_exporter()
    exporter.fetch_repos = MagicMock(return_value=["repo-a", "repo-b"])

    def fake_get_repo_info(repo):
        if repo == "repo-b":
            raise RuntimeError("boom")
        return {"Repository Name": "repo-a"}

    exporter.get_repo_info = fake_get_repo_info
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter.update_google_sheet.assert_called_once()
    written_df = exporter.update_google_sheet.call_args[0][0]
    assert len(written_df) == 1
    out = capsys.readouterr().out
    assert "ERROR: Cannot fetch" in out


def test_run_reports_error_and_returns_when_fetch_repos_fails(capsys):
    exporter = make_exporter()
    exporter.fetch_repos = MagicMock(side_effect=RuntimeError("no access"))
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter.update_google_sheet.assert_not_called()
    out = capsys.readouterr().out
    assert "ERROR: Could not fetch repos" in out


def test_run_reports_error_when_no_data_collected(capsys):
    exporter = make_exporter()
    exporter.fetch_repos = MagicMock(return_value=["repo-a"])
    exporter.get_repo_info = MagicMock(side_effect=RuntimeError("boom"))
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter.update_google_sheet.assert_not_called()
    out = capsys.readouterr().out
    assert "ERROR: No data collected" in out
    
    
# _log_error / error_mode

def _make_error_mode_exporter(tmp_path, error_mode):
    """
    Build a GitHubExporter with update_google_sheet mocked out, so no real
    Google Sheets access is needed to test BaseExporter's error_mode logic.
    """
    log_path = tmp_path / "errors.log"
    exporter = GitHubExporter(
        org_name="TestOrg",
        spreadsheet_id="fake-id",
        sheet_name="fake-sheet",
        creds_path="fake-creds.json",
        error_mode=error_mode,
        error_log_path=str(log_path),
    )
    exporter.update_google_sheet = MagicMock()
    return exporter, log_path


def _good_and_bad_repos():
    good_repo = MagicMock(name="good_repo")
    good_repo.name = "good-repo"

    bad_repo = MagicMock(name="bad_repo")
    bad_repo.name = "bad-repo"

    return good_repo, bad_repo


def _fake_get_repo_info(bad_repo):
    """Return a get_repo_info stub that raises only for bad_repo."""
    def _inner(repo):
        if repo is bad_repo:
            raise RuntimeError("Simulated failure for testing")
        return {"Repository Name": repo.name, "Stars": 42}
    return _inner


def test_error_mode_log_writes_failed_repo_to_log_file(tmp_path):
    exporter, log_path = _make_error_mode_exporter(tmp_path, error_mode="log")
    good_repo, bad_repo = _good_and_bad_repos()

    exporter.fetch_repos = MagicMock(return_value=[good_repo, bad_repo])
    exporter.get_repo_info = _fake_get_repo_info(bad_repo)

    exporter.run()

    assert exporter.update_google_sheet.called
    written_df = exporter.update_google_sheet.call_args[0][0]
    assert list(written_df["Repository Name"]) == ["good-repo"]

    assert log_path.exists()
    log_contents = log_path.read_text()
    assert "TestOrg" in log_contents
    assert "/bad-repo" in log_contents
    assert "RuntimeError" in log_contents
    assert "Simulated failure for testing" in log_contents


def test_error_mode_console_does_not_write_log_file(tmp_path):
    exporter, log_path = _make_error_mode_exporter(tmp_path, error_mode="console")
    good_repo, bad_repo = _good_and_bad_repos()

    exporter.fetch_repos = MagicMock(return_value=[good_repo, bad_repo])
    exporter.get_repo_info = _fake_get_repo_info(bad_repo)

    exporter.run()

    assert exporter.update_google_sheet.called
    written_df = exporter.update_google_sheet.call_args[0][0]
    assert list(written_df["Repository Name"]) == ["good-repo"]

    assert not log_path.exists()


def test_invalid_error_mode_raises_value_error():
    with pytest.raises(ValueError, match="Invalid error_mode"):
        GitHubExporter(
            org_name="TestOrg",
            spreadsheet_id="fake-id",
            sheet_name="fake-sheet",
            creds_path="fake-creds.json",
            error_mode="bogus",
        )


def test_error_mode_log_failure_does_not_raise(tmp_path):
    """
    If writing to the log file itself fails, run() should still complete
    (a log write failure shouldn't abort the export).
    """
    bad_log_path = tmp_path / "no_such_dir" / "errors.log"
    exporter, _ = _make_error_mode_exporter(tmp_path, error_mode="log")
    exporter.error_log_path = str(bad_log_path)

    good_repo, bad_repo = _good_and_bad_repos()
    exporter.fetch_repos = MagicMock(return_value=[good_repo, bad_repo])
    exporter.get_repo_info = _fake_get_repo_info(bad_repo)

    exporter.run()  # should not raise

    assert exporter.update_google_sheet.called
    
    
# error_mode="column": run() behavior

def test_error_mode_column_marks_successes_with_status_ok():
    exporter = make_exporter()
    exporter.error_mode = "column"
    exporter.fetch_repos = MagicMock(return_value=["repo-a", "repo-b"])
    exporter.get_repo_info = MagicMock(side_effect=[
        {"Repository Name": "repo-a"},
        {"Repository Name": "repo-b"},
    ])
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    args, kwargs = exporter.update_google_sheet.call_args
    written_df = args[0]
    assert list(written_df["Status"]) == ["OK", "OK"]
    assert kwargs["errors"] is None


def test_error_mode_column_records_failed_repo_and_keeps_successes():
    exporter = make_exporter()
    exporter.error_mode = "column"
    good_repo = MagicMock()
    good_repo.name = "good-repo"
    bad_repo = MagicMock()
    bad_repo.name = "bad-repo"
    bad_repo.full_name = "Imageomics/bad-repo"
    bad_repo.html_url = "https://github.com/Imageomics/bad-repo"

    exporter.fetch_repos = MagicMock(return_value=[good_repo, bad_repo])

    def fake_get_repo_info(repo):
        if repo is bad_repo:
            raise RuntimeError("boom")
        return {"Repository Name": "good-repo"}

    exporter.get_repo_info = fake_get_repo_info
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    args, kwargs = exporter.update_google_sheet.call_args
    written_df = args[0]
    assert list(written_df["Repository Name"]) == ["good-repo"]
    assert list(written_df["Status"]) == ["OK"]

    errors = kwargs["errors"]
    assert len(errors) == 1
    assert errors[0]["Repository Name"] == '=HYPERLINK("https://github.com/Imageomics/bad-repo", "Imageomics/bad-repo")'
    assert errors[0]["Status"].startswith("ERROR: RuntimeError: boom")


def test_error_mode_column_falls_back_when_error_repo_name_raises():
    exporter = make_exporter()
    exporter.error_mode = "column"
    bad_repo = MagicMock()
    bad_repo.name = "bad-repo"
    exporter._error_repo_name = MagicMock(side_effect=Exception("broken helper"))
    exporter.fetch_repos = MagicMock(return_value=[bad_repo])
    exporter.get_repo_info = MagicMock(side_effect=RuntimeError("boom"))
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    _, kwargs = exporter.update_google_sheet.call_args
    errors = kwargs["errors"]
    # falls back to _repo_label() ("/bad-repo") with the leading slash stripped
    assert errors[0]["Repository Name"] == "bad-repo"


def test_error_mode_column_all_repos_fail_still_writes_errors(capsys):
    exporter = make_exporter()
    exporter.error_mode = "column"
    bad_repo = MagicMock()
    bad_repo.name = "bad-repo"
    bad_repo.full_name = "Imageomics/bad-repo"
    bad_repo.html_url = "https://github.com/Imageomics/bad-repo"
    exporter.fetch_repos = MagicMock(return_value=[bad_repo])
    exporter.get_repo_info = MagicMock(side_effect=RuntimeError("boom"))
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter.update_google_sheet.assert_called_once()
    args, kwargs = exporter.update_google_sheet.call_args
    assert args[0].empty
    assert len(kwargs["errors"]) == 1

    out = capsys.readouterr().out
    assert "ERROR: No data collected" not in out


def test_error_mode_console_does_not_add_status_key():
    exporter = make_exporter()  # default error_mode "console"
    exporter.fetch_repos = MagicMock(return_value=["repo-a"])
    exporter.get_repo_info = MagicMock(return_value={"Repository Name": "repo-a"})
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    args, kwargs = exporter.update_google_sheet.call_args
    assert "Status" not in args[0].columns
    assert kwargs["errors"] is None


def test_column_error_mode_is_valid():
    exporter = GitHubExporter(
        org_name="TestOrg",
        spreadsheet_id="fake-id",
        sheet_name="fake-sheet",
        creds_path="fake-creds.json",
        error_mode="column",
    )
    assert exporter.error_mode == "column"


# _write_error_statuses

def test_write_error_statuses_updates_only_status_cell_for_existing_row():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [
        ["Imageomics GH Repos"],
        ["Repository Name", "Stars", "Status"],
        ['=HYPERLINK("https://github.com/Imageomics/bad-repo", "bad-repo")', "5", ""],
    ]
    header = ["Repository Name", "Stars", "Status"]
    errors = [{
        "Repository Name": '=HYPERLINK("https://github.com/Imageomics/bad-repo", "bad-repo")',
        "Status": "ERROR: RuntimeError: boom",
    }]

    exporter._write_error_statuses(sheet, header, errors)

    sheet.spreadsheet.values_batch_update.assert_called_once()
    body = sheet.spreadsheet.values_batch_update.call_args.kwargs["body"]
    data = body["data"]
    assert len(data) == 1  # only Status cell touched, not Repository Name or Stars
    assert "C3" in data[0]["range"]  # Status = 3rd column, row 3 (1-indexed, after 2 header rows)
    assert data[0]["values"] == [["ERROR: RuntimeError: boom"]]
    sheet.get_all_values.assert_called_once_with(value_render_option="FORMULA")


def test_write_error_statuses_appends_new_row_for_unseen_repo():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [
        ["Imageomics GH Repos"],
        ["Repository Name", "Stars", "Status"],
    ]
    header = ["Repository Name", "Stars", "Status"]
    errors = [{
        "Repository Name": '=HYPERLINK("https://github.com/Imageomics/new-bad-repo", "new-bad-repo")',
        "Status": "ERROR: RuntimeError: boom",
    }]

    exporter._write_error_statuses(sheet, header, errors)

    body = sheet.spreadsheet.values_batch_update.call_args.kwargs["body"]
    data = body["data"]
    assert len(data) == 2  # Repository Name + Status cells; Stars is left blank
    ranges = [item["range"] for item in data]
    assert any("A3" in r for r in ranges)
    assert any("C3" in r for r in ranges)


def test_write_error_statuses_noop_when_status_column_missing():
    exporter = make_exporter()
    sheet = MagicMock()
    header = ["Repository Name", "Stars"]  # no Status column synced yet
    errors = [{"Repository Name": "r", "Status": "ERROR: x"}]

    exporter._write_error_statuses(sheet, header, errors)

    sheet.get_all_values.assert_not_called()
    sheet.spreadsheet.values_batch_update.assert_not_called()


def test_write_error_statuses_noop_when_errors_empty():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.get_all_values.return_value = [["title"], ["Repository Name", "Status"]]
    header = ["Repository Name", "Status"]

    exporter._write_error_statuses(sheet, header, [])

    sheet.spreadsheet.values_batch_update.assert_not_called()

def test_write_error_statuses_same_name_different_owner_gets_new_row():
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [
        ["title"],
        ["Repository Name", "Stars", "Status"],
        ['=HYPERLINK("https://github.com/Imageomics/AcuityView", "Imageomics/AcuityView")', "5", ""],
    ]
    header = ["Repository Name", "Stars", "Status"]
    errors = [{
        "Repository Name": '=HYPERLINK("https://github.com/eleanorcaves/AcuityView", "eleanorcaves/AcuityView")',
        "Status": "ERROR: x",
    }]

    exporter._write_error_statuses(sheet, header, errors)

    data = sheet.spreadsheet.values_batch_update.call_args.kwargs["body"]["data"]
    ranges = [d["range"] for d in data]
    assert any(r.endswith("A4") for r in ranges)     
    assert any(r.endswith("C4") for r in ranges)    
    assert not any(r.endswith("C3") for r in ranges)  
    
# update_google_sheet: errors wiring

def test_update_google_sheet_calls_write_error_statuses_when_errors_given():
    exporter = make_exporter()
    exporter._get_sheet = MagicMock()
    sheet = exporter._get_sheet.return_value
    sheet.row_values.return_value = ["Repository Name", "Stars", "Status"]
    exporter._sync_new_columns = MagicMock(side_effect=lambda s, d, h: h)
    exporter._build_batch_body = MagicMock(return_value=([], []))
    exporter._write_batch = MagicMock()
    exporter._apply_conditional_formatting = MagicMock()
    exporter._write_error_statuses = MagicMock()

    df = pd.DataFrame([{"Repository Name": "r", "Status": "OK"}])
    errors = [{"Repository Name": "bad", "Status": "ERROR: x"}]

    exporter.update_google_sheet(df, errors=errors)

    exporter._write_error_statuses.assert_called_once()


def test_update_google_sheet_no_errors_skips_write_error_statuses():
    exporter = make_exporter()
    exporter._get_sheet = MagicMock()
    sheet = exporter._get_sheet.return_value
    sheet.row_values.return_value = ["Repository Name"]
    exporter._sync_new_columns = MagicMock(side_effect=lambda s, d, h: h)
    exporter._build_batch_body = MagicMock(return_value=([], []))
    exporter._write_batch = MagicMock()
    exporter._apply_conditional_formatting = MagicMock()
    exporter._write_error_statuses = MagicMock()

    df = pd.DataFrame([{"Repository Name": "r"}])

    exporter.update_google_sheet(df)

    exporter._write_error_statuses.assert_not_called()


def test_update_google_sheet_skips_normal_write_when_df_empty():
    exporter = make_exporter()
    exporter._get_sheet = MagicMock()
    sheet = exporter._get_sheet.return_value
    sheet.row_values.return_value = ["Repository Name"]
    exporter._sync_new_columns = MagicMock(side_effect=lambda s, d, h: h)
    exporter._build_batch_body = MagicMock()
    exporter._write_batch = MagicMock()
    exporter._apply_conditional_formatting = MagicMock()
    exporter._write_error_statuses = MagicMock()

    df = pd.DataFrame()
    errors = [{"Repository Name": "bad", "Status": "ERROR: x"}]

    exporter.update_google_sheet(df, errors=errors)

    exporter._build_batch_body.assert_not_called()
    exporter._write_batch.assert_not_called()
    exporter._apply_conditional_formatting.assert_not_called()
    exporter._write_error_statuses.assert_called_once()


def test_update_google_sheet_ensures_status_column_when_all_repos_failed():
    exporter = make_exporter()
    exporter._get_sheet = MagicMock()
    sheet = exporter._get_sheet.return_value
    sheet.row_values.return_value = ["Repository Name"]

    # First _sync_new_columns call (df is empty) adds nothing; the fallback
    # call with pd.DataFrame(columns=["Repository Name", "Status"]) is what adds "Status".
    def fake_sync(s, d, h):
        if "Status" in d.columns and "Status" not in h:
            return h + ["Status"]
        return h

    exporter._sync_new_columns = MagicMock(side_effect=fake_sync)
    exporter._write_error_statuses = MagicMock()

    df = pd.DataFrame()
    errors = [{"Repository Name": "bad", "Status": "ERROR: x"}]

    exporter.update_google_sheet(df, errors=errors)

    assert exporter._sync_new_columns.call_count == 2
    header_passed = exporter._write_error_statuses.call_args[0][1]
    assert "Status" in header_passed
  
    
def test_update_google_sheet_syncs_name_and_status_when_header_empty_and_all_failed():
    exporter = make_exporter()
    exporter._get_sheet = MagicMock()
    sheet = exporter._get_sheet.return_value
    sheet.row_values.return_value = []

    def fake_sync(s, d, h):
        return h + [c for c in d.columns if c not in h]

    exporter._sync_new_columns = MagicMock(side_effect=fake_sync)
    exporter._write_error_statuses = MagicMock()

    errors = [{"Repository Name": "bad", "Status": "ERROR: x"}]
    exporter.update_google_sheet(pd.DataFrame(), errors=errors)

    header_passed = exporter._write_error_statuses.call_args[0][1]
    assert header_passed == ["Repository Name", "Status"]
    
    
# repo_visibility parsing / filtering

@pytest.mark.parametrize(
    "value, expected",
    [
        (None, "all"),
        ("", "all"),
        ("all", "all"),
        ("public", "public"),
        ("private", "private"),
        (" Private ", "private"),
    ],
)


def test_parse_repo_visibility(value, expected):
    assert BaseExporter._parse_repo_visibility(value) == expected

def test_parse_repo_visibility_invalid_raises():
    with pytest.raises(ValueError, match="Invalid repo_visibility"):
        BaseExporter._parse_repo_visibility("secret")

def test_init_defaults_repo_visibility_to_all():
    assert make_exporter().repo_visibility == "all"

def test_init_invalid_repo_visibility_raises():
    with pytest.raises(ValueError, match="Invalid repo_visibility"):
        GitHubExporter(
            org_name="imageomics",
            spreadsheet_id="sheet123",
            sheet_name="GH-Repos",
            creds_path="fake.json",
            repo_visibility="secret",
        )


def test_filter_by_visibility_all_keeps_everything():
    exporter = make_exporter()
    repos = [SimpleNamespace(private=True), SimpleNamespace(private=False)]
    assert exporter._filter_by_visibility(repos) == repos


def test_filter_by_visibility_private_keeps_only_private():
    exporter = make_exporter()
    exporter.repo_visibility = "private"
    priv, pub = SimpleNamespace(private=True), SimpleNamespace(private=False)
    assert exporter._filter_by_visibility([priv, pub]) == [priv]


def test_filter_by_visibility_public_keeps_only_public():
    exporter = make_exporter()
    exporter.repo_visibility = "public"
    priv, pub = SimpleNamespace(private=True), SimpleNamespace(private=False)
    assert exporter._filter_by_visibility([priv, pub]) == [pub]


def test_filter_by_visibility_handles_repo_type_tuples():
    exporter = make_exporter()
    exporter.repo_visibility = "public"
    priv, pub = SimpleNamespace(private=True), SimpleNamespace(private=False)
    repos = [(priv, "model"), (pub, "dataset")]
    assert exporter._filter_by_visibility(repos) == [(pub, "dataset")]


def test_run_applies_visibility_filter_before_fetching_info():
    exporter = make_exporter()
    exporter.repo_visibility = "private"
    priv = SimpleNamespace(name="priv-repo", private=True)
    pub = SimpleNamespace(name="pub-repo", private=False)
    exporter.fetch_repos = MagicMock(return_value=[pub, priv])
    exporter.get_repo_info = MagicMock(return_value={"Repository Name": "priv-repo"})
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter.get_repo_info.assert_called_once_with(priv)
    
# repo_list support

def test_source_label_uses_org_name_or_falls_back_to_repo_list():
    exporter = make_exporter()
    assert exporter.source_label == "imageomics"
    exporter.org_name = None
    assert exporter.source_label == "the provided repo list"


def test_run_passes_repo_list_to_fetch_repos():
    exporter = make_exporter()
    exporter.org_name = None
    exporter.repo_list = ["imageomics/a"]
    exporter.fetch_repos = MagicMock(return_value=[])
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter.fetch_repos.assert_called_once_with(["imageomics/a"])


def test_repo_log_id_uses_full_name_when_no_org():
    exporter = make_exporter()
    exporter.org_name = None
    repo = MagicMock()
    repo.name = "bad-repo"
    repo.full_name = "someone/bad-repo"

    assert exporter._repo_log_id(repo) == "someone/bad-repo"


def test_run_skips_visibility_filter_when_repo_list_given():
    """Repo-list stubs have no .private attribute, so filtering them would
    wrongly drop every repo when repo_visibility="private"."""
    exporter = make_exporter()
    exporter.org_name = None
    exporter.repo_list = ["imageomics/a"]
    exporter.repo_visibility = "private"
    stub = SimpleNamespace(name="a", full_name="imageomics/a", html_url="https://github.com/imageomics/a")
    exporter.fetch_repos = MagicMock(return_value=[stub])
    exporter._fetch_one = MagicMock(return_value={"Repository Name": "a"})
    exporter.update_google_sheet = MagicMock()

    exporter.run()

    exporter._fetch_one.assert_called_once_with(stub)
    
def test_extract_repo_key_uses_url_from_hyperlink_and_lowercases():
    val = '=HYPERLINK("https://github.com/Imageomics/AcuityView", "Imageomics/AcuityView")'
    assert BaseExporter.extract_repo_key(val) == "https://github.com/imageomics/acuityview"


def test_extract_repo_key_plain_string_passthrough():
    assert BaseExporter.extract_repo_key(" Just-A-Name ") == "just-a-name"


def test_build_batch_body_same_name_different_owner_gets_new_row():
    """Regression for #98: same repo name, different owner must not overwrite."""
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [
        ["title"],
        ["Repository Name", "Stars"],
        ['=HYPERLINK("https://github.com/Imageomics/AcuityView", "Imageomics/AcuityView")', "3"],
    ]
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([
        {"Repository Name": '=HYPERLINK("https://github.com/eleanorcaves/AcuityView", "eleanorcaves/AcuityView")', "Stars": 8},
    ])

    batch_body, existing = exporter._build_batch_body(sheet, df, header)

    assert len(existing) == 4 
    ranges = [item["range"] for item in batch_body]
    assert any("A4" in r for r in ranges)      
    assert not any("3" in r.split("!")[1] for r in ranges)  
    
def test_build_batch_body_matches_old_format_row_by_url():
    """A row written before #98 (label = repo name only) must still be
    updated in place, not duplicated, once the label becomes owner/repo."""
    exporter = make_exporter()
    sheet = MagicMock()
    sheet.title = "GH-Repos"
    sheet.get_all_values.return_value = [
        ["title"],
        ["Repository Name", "Stars"],
        ['=HYPERLINK("https://github.com/Imageomics/AcuityView", "AcuityView")', "3"],
    ]
    header = ["Repository Name", "Stars"]
    df = pd.DataFrame([{
        "Repository Name": '=HYPERLINK("https://github.com/Imageomics/AcuityView", "Imageomics/AcuityView")',
        "Stars": 8,
    }])

    batch_body, existing = exporter._build_batch_body(sheet, df, header)

    assert len(existing) == 3  
    ranges = [item["range"] for item in batch_body]
    assert any(r.endswith("A3") for r in ranges)  