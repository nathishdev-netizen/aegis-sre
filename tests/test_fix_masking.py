"""A patch that makes the error stop by catching it is not a fix. Seen live: a NameError
typo "fixed" with try/except returning the default result, which passed its reproducer."""

from types import SimpleNamespace

from atandra.l8_action.remediate import _masks_error

FAILING = [SimpleNamespace(source='allowed_fields=", ".join(sorted(_ALLOWED_CRM_FIELD)),')]

MASKED = """--- a/agents/classify.py
+++ b/agents/classify.py
@@ -57,7 +57,11 @@
-\tprompt = _PROMPT.format(
-\t\tallowed_fields=", ".join(sorted(_ALLOWED_CRM_FIELD)),
-\t)
+\ttry:
+\t\tprompt = _PROMPT.format(
+\t\t\tallowed_fields=", ".join(sorted(_ALLOWED_CRM_FIELD)),
+\t\t)
+\texcept Exception:
+\t\treturn dict(_DEFAULT_RESULT)
"""

CORRECTED = """--- a/agents/classify.py
+++ b/agents/classify.py
@@ -62 +62 @@
-\t\tallowed_fields=", ".join(sorted(_ALLOWED_CRM_FIELD)),
+\t\tallowed_fields=", ".join(sorted(_ALLOWED_CRM_FIELDS)),
"""


def test_catch_all_around_the_unchanged_failing_line_is_masking():
    assert "catch-all except" in _masks_error(MASKED, FAILING)
    assert "catch-all except" in _masks_error(MASKED.replace("except Exception:", "except:"), FAILING)


def test_correcting_the_line_is_not_masking():
    assert _masks_error(CORRECTED, FAILING) == ""


def test_a_specific_guard_for_an_outside_failure_is_allowed():
    guard = MASKED.replace("except Exception:", "except httpx.TimeoutException:")
    assert _masks_error(guard, FAILING) == ""
