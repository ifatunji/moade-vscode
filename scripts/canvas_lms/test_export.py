#!/usr/bin/env python3
"""Pure-helper unit tests for canvas.export.

No network, no Canvas creds. Exercises slugify, parse_term_prefix,
course_dirname, _frontmatter, and html_to_markdown.

Run directly:
    python3 scripts/canvas_lms/test_export.py
"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_PARENT = _HERE.parent
# Running as a script prepends this directory to sys.path, which loads canvas.py as
# a top-level module and breaks relative imports inside canvas_lms/.
if sys.path and Path(sys.path[0]).resolve() == _HERE:
    sys.path.pop(0)
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))

# In meta the parent package is `canvas`; in the extension copy it's `canvas_lms`.
try:
    from canvas.export import (  # noqa: E402
        _alnum,
        _check_writable,
        _validate_export_destination,
        _is_transient_canvas_error,
        _retry_canvas,
        _strip_alnum_prefix,
        _term_tokens,
        _write_recovery_note,
        build_lossy_index,
        build_manifest_index,
        build_manifest_json,
        course_dirname,
        detect_lossy_constructs,
        html_to_markdown,
        parse_term_prefix,
        render_assignment,
        render_module,
        render_page,
        render_syllabus,
        slugify,
    )
    from canvas.export import _frontmatter, _md_doc  # noqa: E402
    from canvas.exceptions import (  # noqa: E402
        CanvasAuthenticationError,
        CanvasHTTPError,
        CanvasNotFoundError,
        CanvasRateLimitError,
        CanvasValidationError,
    )
except ImportError:
    if not (_PARENT / "canvas_lms" / "__init__.py").is_file():
        raise
    from canvas_lms.export import (  # noqa: E402
        _alnum,
        _check_writable,
        _validate_export_destination,
        _is_transient_canvas_error,
        _retry_canvas,
        _strip_alnum_prefix,
        _term_tokens,
        _write_recovery_note,
        build_lossy_index,
        build_manifest_index,
        build_manifest_json,
        course_dirname,
        detect_lossy_constructs,
        html_to_markdown,
        parse_term_prefix,
        render_assignment,
        render_module,
        render_page,
        render_syllabus,
        slugify,
    )
    from canvas_lms.export import _frontmatter, _md_doc  # noqa: E402
    from canvas_lms.exceptions import (  # noqa: E402
        CanvasAuthenticationError,
        CanvasHTTPError,
        CanvasNotFoundError,
        CanvasRateLimitError,
        CanvasValidationError,
    )

import tempfile  # noqa: E402
from unittest.mock import patch  # noqa: E402

import yaml  # noqa: E402


# ---------------------------------------------------------------------------
# slugify
# ---------------------------------------------------------------------------

def test_slugify_basic():
    assert slugify("Hello World") == "hello-world"


def test_slugify_empty_returns_untitled():
    assert slugify("") == "untitled"
    assert slugify(None) == "untitled"


def test_slugify_unicode_strips_to_ascii():
    assert slugify("Café à la mode") == "cafe-a-la-mode"


def test_slugify_truncates_at_word_boundary():
    # 62 chars; max_len=60 lands on 't' inside 'society' — should snap back
    name = "afroamer151-introduction-to-contemporary-afro-american-society"
    assert len(name) == 62
    out = slugify(name, max_len=60)
    assert "socie" not in out, "must not produce mid-word truncation"
    assert out.endswith("american") or out.endswith("society"), out


def test_slugify_keeps_full_word_when_boundary_falls_on_hyphen():
    # max_len=11 lands on '-' between hello and world — keep "hello-world"...
    # Actually 'hello-world' is 11 chars, position 11 is end of string.
    # Use 'hello-world-foo' (15) with max_len=11: collapsed[11] is '-'.
    out = slugify("Hello World Foo", max_len=11)
    assert out == "hello-world", out


def test_slugify_returns_untitled_when_truncation_empties_string():
    out = slugify("aaaaaaaaaaaaaaaaaaaa", max_len=5)
    # No hyphens in input; 5-char truncation rstrips to "aaaaa".
    assert out == "aaaaa"


# ---------------------------------------------------------------------------
# parse_term_prefix
# ---------------------------------------------------------------------------

def test_parse_term_prefix_fall_two_year_span():
    assert parse_term_prefix({"name": "Fall 2025-2026"}) == "2025-FA"


def test_parse_term_prefix_spring_full_year():
    assert parse_term_prefix({"name": "Spring 2026"}) == "2026-SP"


def test_parse_term_prefix_short_season():
    assert parse_term_prefix({"name": "FA25"}) == "2025-FA"


def test_parse_term_prefix_falls_back_to_start_at():
    assert parse_term_prefix({"name": "Default Term", "start_at": "2024-09-03T00:00:00Z"}) == "2024-XX"


def test_parse_term_prefix_none_returns_zero():
    assert parse_term_prefix(None) == "0000-XX"
    assert parse_term_prefix({}) == "0000-XX"


# ---------------------------------------------------------------------------
# _alnum and _strip_alnum_prefix
# ---------------------------------------------------------------------------

def test_alnum_strips_punctuation_and_lowercases():
    assert _alnum("FA25-AfroAmer 151_001") == "fa25afroamer151001"


def test_strip_alnum_prefix_basic():
    # Common alnum prefix is "afroamer151" (11 chars)
    out = _strip_alnum_prefix("afroamer151-introduction", "afroamer-151")
    assert out == "introduction"


def test_strip_alnum_prefix_no_overlap_returns_target():
    assert _strip_alnum_prefix("hello-world", "foo-bar") == "hello-world"


def test_strip_alnum_prefix_empty_inputs():
    assert _strip_alnum_prefix("", "anything") == ""
    assert _strip_alnum_prefix("anything", "") == "anything"


# ---------------------------------------------------------------------------
# _term_tokens
# ---------------------------------------------------------------------------

def test_term_tokens_fall_2025():
    toks = _term_tokens("2025-FA")
    assert "fa25" in toks
    assert "fall25" in toks
    assert "fa2025" in toks
    assert "fall2025" in toks
    assert "2025fa" in toks


def test_term_tokens_invalid_returns_empty():
    assert _term_tokens("") == []
    assert _term_tokens("garbage") == []


# ---------------------------------------------------------------------------
# course_dirname
# ---------------------------------------------------------------------------

def test_course_dirname_dedups_term_in_code_and_code_in_name():
    course = {
        "term": {"name": "Fall 2025-2026"},
        "course_code": "FA25 AFROAMER 151 001",
        "name": "AFROAMER151: Introduction to Contemporary Afro-American Society (001) FA25",
    }
    out = course_dirname(course)
    # Term prefix preserved
    assert out.startswith("2025-FA--"), out
    # No "fa25" duplication in code component
    parts = out.split("--")
    assert len(parts) == 3, f"expected term--code--name, got {parts}"
    code_part = parts[1]
    assert not code_part.startswith("fa25"), code_part
    assert "afroamer" in code_part
    # No "afroamer151" duplication in name component
    name_part = parts[2]
    assert not name_part.startswith("afroamer151"), name_part
    assert "introduction" in name_part


def test_course_dirname_handles_missing_fields():
    out = course_dirname({})
    assert out == "0000-XX--untitled--untitled"


def test_course_dirname_no_dedup_when_unrelated():
    course = {
        "term": {"name": "Spring 2026"},
        "course_code": "ENGL 101",
        "name": "Composition and Rhetoric",
    }
    out = course_dirname(course)
    assert out == "2026-SP--engl-101--composition-and-rhetoric", out


# ---------------------------------------------------------------------------
# _frontmatter (PyYAML safe_dump)
# ---------------------------------------------------------------------------

def _parse_fm(block: str) -> dict:
    """Pull the YAML body out of a ---...--- block and parse it."""
    assert block.startswith("---\n")
    body, _, _ = block[4:].partition("\n---")
    return yaml.safe_load(body)


def test_frontmatter_handles_colons_and_quotes():
    fm = _frontmatter({
        "name": 'AFROAMER151: "Quoted" Title',
        "course_code": "FA25 AFROAMER 151",
    })
    parsed = _parse_fm(fm)
    assert parsed["name"] == 'AFROAMER151: "Quoted" Title'
    assert parsed["course_code"] == "FA25 AFROAMER 151"


def test_frontmatter_handles_yaml_dangerous_starts():
    fm = _frontmatter({
        "leading_dash": "- minus",
        "leading_bang": "!important",
        "leading_brace": "{not a flow}",
        "leading_pipe": "| literal",
    })
    parsed = _parse_fm(fm)
    assert parsed["leading_dash"] == "- minus"
    assert parsed["leading_bang"] == "!important"
    assert parsed["leading_brace"] == "{not a flow}"
    assert parsed["leading_pipe"] == "| literal"


def test_frontmatter_preserves_none_and_bool_and_int():
    fm = _frontmatter({
        "missing": None,
        "published": True,
        "points_possible": 100,
        "submission_types": ["online_text_entry", "online_upload"],
    })
    parsed = _parse_fm(fm)
    assert parsed["missing"] is None
    assert parsed["published"] is True
    assert parsed["points_possible"] == 100
    assert parsed["submission_types"] == ["online_text_entry", "online_upload"]


def test_frontmatter_preserves_unicode():
    fm = _frontmatter({"name": "Café à la mode — 学習"})
    parsed = _parse_fm(fm)
    assert parsed["name"] == "Café à la mode — 学習"


def test_frontmatter_key_order_preserved():
    fields = {"kind": "x", "canvas_id": 1, "name": "y", "pulled_at": "z"}
    fm = _frontmatter(fields)
    body = fm[4:fm.index("\n---")]
    keys_in_order = [line.split(":", 1)[0] for line in body.strip().split("\n")]
    assert keys_in_order == ["kind", "canvas_id", "name", "pulled_at"], keys_in_order


# ---------------------------------------------------------------------------
# html_to_markdown
# ---------------------------------------------------------------------------

def test_html_to_markdown_empty_returns_empty():
    assert html_to_markdown("") == ""
    assert html_to_markdown(None) == ""


def test_html_to_markdown_basic_conversion():
    html = "<h2>Heading</h2><p>Hello <strong>world</strong>.</p>"
    out = html_to_markdown(html)
    assert "## Heading" in out
    assert "**world**" in out


def test_html_to_markdown_collapses_excess_blank_lines():
    html = "<p>One</p><p>&nbsp;</p><p>&nbsp;</p><p>&nbsp;</p><p>Two</p>"
    out = html_to_markdown(html)
    # No run of 3+ newlines
    assert "\n\n\n" not in out


# ---------------------------------------------------------------------------
# detect_lossy_constructs
# ---------------------------------------------------------------------------

def test_detect_lossy_constructs_empty():
    assert detect_lossy_constructs("") == []
    assert detect_lossy_constructs(None) == []


def test_detect_lossy_constructs_plain_html_returns_empty():
    assert detect_lossy_constructs("<p>Hello <strong>world</strong></p>") == []


def test_detect_lossy_constructs_canvas_file_link():
    html = '<a class="instructure_file_link" href="/courses/1/files/2">syllabus.pdf</a>'
    assert detect_lossy_constructs(html) == ["file_link"]


def test_detect_lossy_constructs_iframe_and_video():
    html = '<iframe src="x"></iframe><a class="instructure_video_thumbnail">x</a>'
    assert detect_lossy_constructs(html) == ["iframe", "video"]


def test_detect_lossy_constructs_math_class_and_tag():
    assert "math" in detect_lossy_constructs('<span class="math inline">x</span>')
    assert "math" in detect_lossy_constructs("<math><mi>x</mi></math>")


def test_detect_lossy_constructs_canvas_api_endpoint_attr():
    html = '<a data-api-endpoint="/api/v1/courses/1/pages/x">x</a>'
    assert detect_lossy_constructs(html) == ["canvas_api_ref"]


def test_detect_lossy_constructs_dedups_and_sorts():
    html = (
        '<iframe></iframe><iframe></iframe>'
        '<a class="instructure_file_link"></a>'
    )
    assert detect_lossy_constructs(html) == ["file_link", "iframe"]


# ---------------------------------------------------------------------------
# _md_doc
# ---------------------------------------------------------------------------

def test_md_doc_omits_lossy_constructs_when_html_is_clean():
    out = _md_doc(
        {"kind": "page", "name": "x"},
        "Title",
        "body",
        empty_body_text="(empty)",
        lossy_html="<p>plain</p>",
    )
    assert "lossy_constructs" not in out


def test_md_doc_injects_lossy_constructs_when_present():
    out = _md_doc(
        {"kind": "page", "name": "x"},
        "Title",
        "body",
        empty_body_text="(empty)",
        lossy_html='<iframe></iframe>',
    )
    assert "lossy_constructs:" in out
    assert "- iframe" in out


def test_md_doc_uses_empty_body_text_when_body_falsy():
    out = _md_doc(
        {"kind": "page"},
        "Title",
        "",
        empty_body_text="(no body)",
    )
    assert "(no body)" in out
    assert "# Title" in out


# ---------------------------------------------------------------------------
# render_* + lossy_constructs end-to-end
# ---------------------------------------------------------------------------

def test_render_assignment_carries_lossy_constructs():
    a = {
        "id": 99,
        "name": "Read syllabus",
        "description": '<a class="instructure_file_link">syllabus.pdf</a>',
    }
    out = render_assignment(a, course_id=1, domain="canvas.example.edu")
    assert "lossy_constructs:" in out
    assert "- file_link" in out


def test_render_page_omits_lossy_constructs_when_clean():
    p = {"page_id": 1, "title": "Welcome", "body": "<p>hi</p>"}
    out = render_page(p, course_id=1, domain="canvas.example.edu")
    assert "lossy_constructs" not in out


def test_render_syllabus_handles_missing_body():
    course = {"id": 1, "name": "Course X"}
    out = render_syllabus(course, domain="canvas.example.edu")
    assert "no syllabus body set" in out
    assert "lossy_constructs" not in out


def test_render_module_emits_structured_items_list():
    module = {
        "id": 10,
        "name": "Week 1",
        "items": [
            {"id": 1, "type": "Page", "title": "Intro", "html_url": "https://x/p/1", "indent": 0, "position": 1, "published": True},
            {"id": 2, "type": "Assignment", "title": "Reading", "html_url": "https://x/a/2", "indent": 1, "position": 2, "published": False},
        ],
    }
    out = render_module(module, course_id=1, domain="canvas.example.edu")
    body, _, _ = out[4:].partition("\n---")
    fm = yaml.safe_load(body)
    assert isinstance(fm.get("items"), list)
    assert len(fm["items"]) == 2
    assert fm["items"][0] == {
        "canvas_id": 1, "type": "Page", "title": "Intro",
        "url": "https://x/p/1", "indent": 0, "position": 1, "published": True,
    }
    # Prose bullets are still rendered for human readers
    assert "* **Page** — [Intro](https://x/p/1)" in out
    assert "    * **Assignment** — [Reading](https://x/a/2)" in out


def test_render_module_omits_items_field_when_no_items():
    module = {"id": 10, "name": "Empty", "items": []}
    out = render_module(module, course_id=1, domain="canvas.example.edu")
    body, _, _ = out[4:].partition("\n---")
    fm = yaml.safe_load(body)
    # PyYAML safe_dump emits nothing for the key when value is None
    assert fm.get("items") is None
    assert "no items returned" in out


# ---------------------------------------------------------------------------
# build_manifest_index / build_manifest_json
# ---------------------------------------------------------------------------

def _sample_manifest():
    return [
        {"kind": "syllabus", "path": "syllabus.md", "name": "Syllabus"},
        {"kind": "assignment", "path": "assignments/0001-a.md", "name": "A", "canvas_id": 11},
        {"kind": "assignment", "path": "assignments/0002-b.md", "name": "B", "canvas_id": 12},
        {"kind": "module", "path": "modules/0001-m.md", "name": "M1", "canvas_id": 21},
        {"kind": "page", "path": "pages/0001-p.md", "name": "P1", "canvas_id": 31},
    ]


def test_build_manifest_index_groups_by_kind_with_string_ids():
    index = build_manifest_index(_sample_manifest())
    assert set(index.keys()) == {"assignment", "module", "page"}
    # Syllabus skipped (no canvas_id)
    assert "syllabus" not in index
    assert index["assignment"]["11"] == "assignments/0001-a.md"
    assert index["assignment"]["12"] == "assignments/0002-b.md"
    assert index["module"]["21"] == "modules/0001-m.md"
    assert index["page"]["31"] == "pages/0001-p.md"


def test_build_manifest_index_skips_entries_without_canvas_id():
    out = build_manifest_index([
        {"kind": "page", "path": "pages/x.md", "name": "X"},  # no canvas_id
        {"kind": "page", "path": "pages/y.md", "name": "Y", "canvas_id": 7},
    ])
    assert out == {"page": {"7": "pages/y.md"}}


def test_build_manifest_json_shape_and_required_fields():
    course = {
        "id": 101001,
        "course_code": "AFROAMER 151",
        "name": "Intro",
        "term": {"name": "Fall 2025"},
        "workflow_state": "available",
    }
    counts = {"assignments": 2, "modules": 1, "pages": 1, "page_errors": 0}
    payload = build_manifest_json(
        course, "canvas.example.edu", counts, _sample_manifest(), errors=None,
    )
    assert payload["schema_version"] == 1
    assert payload["course"]["canvas_id"] == 101001
    assert payload["course"]["term"] == "Fall 2025"
    assert payload["course"]["html_url"] == "https://canvas.example.edu/courses/101001"
    assert payload["counts"] == counts
    assert isinstance(payload["manifest"], list) and len(payload["manifest"]) == 5
    assert payload["id_index"]["assignment"]["11"] == "assignments/0001-a.md"
    assert payload["errors"] == {}


def test_build_manifest_json_propagates_errors_block():
    payload = build_manifest_json(
        {"id": 1}, "x.edu", {"assignments": 0, "modules": 0, "pages": 0},
        [], errors={"pages": [{"url_slug": "broken", "error": "404"}]},
    )
    assert payload["errors"]["pages"][0]["url_slug"] == "broken"


def test_build_manifest_json_includes_lossy_index_when_present():
    manifest = [
        {"kind": "syllabus", "path": "syllabus.md", "name": "Syllabus", "canvas_id": 1},
        {"kind": "assignment", "path": "a/1.md", "name": "A", "canvas_id": 11,
         "lossy_constructs": ["file_link"]},
        {"kind": "assignment", "path": "a/2.md", "name": "B", "canvas_id": 12,
         "lossy_constructs": None},  # clean entry — must not appear in lossy_index
    ]
    payload = build_manifest_json(
        {"id": 1}, "x.edu", {"assignments": 2, "modules": 0, "pages": 0}, manifest,
    )
    assert payload["lossy_index"] == {"assignment": {"11": ["file_link"]}}


def test_build_lossy_index_skips_clean_and_missing_canvas_id():
    manifest = [
        {"kind": "page", "path": "p/x.md", "lossy_constructs": ["iframe"]},  # no canvas_id
        {"kind": "page", "canvas_id": 7, "path": "p/y.md"},  # no lossy_constructs
        {"kind": "page", "canvas_id": 8, "path": "p/z.md", "lossy_constructs": []},  # empty list
    ]
    assert build_lossy_index(manifest) == {}


# ---------------------------------------------------------------------------
# _is_transient_canvas_error / _retry_canvas
# ---------------------------------------------------------------------------

def test_transient_classifier_5xx_yes_4xx_no():
    assert _is_transient_canvas_error(CanvasHTTPError(503, "u")) is True
    assert _is_transient_canvas_error(CanvasHTTPError(502, "u")) is True
    assert _is_transient_canvas_error(CanvasHTTPError(500, "u")) is True
    assert _is_transient_canvas_error(CanvasHTTPError(404, "u")) is False
    assert _is_transient_canvas_error(CanvasHTTPError(400, "u")) is False


def test_transient_classifier_rate_limit_yes_auth_no():
    assert _is_transient_canvas_error(CanvasRateLimitError()) is True
    assert _is_transient_canvas_error(CanvasAuthenticationError("nope")) is False
    assert _is_transient_canvas_error(CanvasNotFoundError("nope")) is False


def test_transient_classifier_connection_errors_by_name():
    class ConnectionError(Exception):  # noqa: A001
        pass
    class ReadTimeout(Exception):
        pass
    class ValueError(Exception):  # noqa: A001
        pass
    assert _is_transient_canvas_error(ConnectionError()) is True
    assert _is_transient_canvas_error(ReadTimeout()) is True
    assert _is_transient_canvas_error(ValueError()) is False


def test_retry_canvas_succeeds_after_transient_then_success():
    calls = []
    sleeps = []
    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise CanvasHTTPError(503, "u")
        return "ok"
    assert _retry_canvas(fn, sleep=sleeps.append) == "ok"
    assert len(calls) == 3
    # Two sleeps between three attempts
    assert len(sleeps) == 2
    # Backoff is monotonic (1s, 2s)
    assert sleeps[0] == 1.0 and sleeps[1] == 2.0


def test_retry_canvas_does_not_retry_4xx():
    calls = []
    def fn():
        calls.append(1)
        raise CanvasHTTPError(404, "u")
    try:
        _retry_canvas(fn, sleep=lambda _s: None)
    except CanvasHTTPError as e:
        assert e.status_code == 404
    assert len(calls) == 1


def test_retry_canvas_gives_up_after_max_attempts():
    calls = []
    def fn():
        calls.append(1)
        raise CanvasHTTPError(500, "u")
    try:
        _retry_canvas(fn, sleep=lambda _s: None)
        raise AssertionError("expected re-raise")
    except CanvasHTTPError:
        pass
    assert len(calls) == 3


# ---------------------------------------------------------------------------
# _check_writable
# ---------------------------------------------------------------------------


def test_validate_export_destination_rejects_git_worktree_root():
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "worktree"
        target.mkdir()
        (target / ".git").mkdir()
        try:
            _validate_export_destination(target)
            raise AssertionError("expected CanvasValidationError")
        except CanvasValidationError as exc:
            assert "Git worktree root" in str(exc)


def test_validate_export_destination_allows_dedicated_child():
    with tempfile.TemporaryDirectory() as tmp:
        parent = Path(tmp) / "worktree"
        parent.mkdir()
        (parent / ".git").mkdir()
        _validate_export_destination(parent / "exports")

def test_check_writable_creates_dest_and_passes():
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "subdir"
        _check_writable(target)
        assert target.is_dir()


def test_check_writable_removes_probe():
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)
        _check_writable(target)
        assert list(target.iterdir()) == []


def test_check_writable_wraps_probe_permission_error():
    denied = PermissionError("probe write denied")
    with tempfile.TemporaryDirectory() as tmp, patch.object(tempfile, "NamedTemporaryFile") as create:
        target = Path(tmp)
        probe = create.return_value.__enter__.return_value
        probe.write.side_effect = denied
        try:
            _check_writable(target)
            raise AssertionError("expected OSError on denied probe write")
        except OSError as e:
            assert "not writable" in str(e).lower()
            assert e.__cause__ is denied
        create.assert_called_once_with(prefix=".canvas-pull-writetest-", dir=str(target), delete=True)
        probe.write.assert_called_once()


# ---------------------------------------------------------------------------
# _write_recovery_note
# ---------------------------------------------------------------------------

def test_write_recovery_note_drops_a_readable_file():
    with tempfile.TemporaryDirectory() as tmp:
        parent = Path(tmp)
        final = parent / "course-dir"
        tomb = parent / "course-dir.old-1234"
        _write_recovery_note(parent, final, tomb,
                             RuntimeError("forward broke"),
                             RuntimeError("rollback also broke"))
        notes = sorted(parent.glob(".canvas-pull-recovery-*.txt"))
        assert len(notes) == 1
        body = notes[0].read_text(encoding="utf-8")
        assert "course-dir" in body
        assert "course-dir.old-1234" in body
        assert "forward broke" in body
        assert "rollback also broke" in body
        assert f"mv {tomb!s}" in body


# ---------------------------------------------------------------------------
# Test runner (no pytest required)
# ---------------------------------------------------------------------------

def _run_all() -> int:
    failures: list[tuple[str, BaseException]] = []
    test_fns = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    for fn in test_fns:
        try:
            fn()
        except BaseException as e:  # noqa: BLE001
            failures.append((fn.__name__, e))
    if failures:
        print(f"FAIL: {len(failures)}/{len(test_fns)} tests failed")
        for name, err in failures:
            print(f"  - {name}: {type(err).__name__}: {err}")
        return 1
    print(f"PASS: {len(test_fns)} tests")
    return 0


if __name__ == "__main__":
    sys.exit(_run_all())
