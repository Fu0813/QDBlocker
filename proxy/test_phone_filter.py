import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("phone_filter", Path(__file__).resolve().parents[1] / "app/src/main/assets/QDBlocker.py")
phone = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phone)


class Bridge:
    enabled = True
    paragraphs = True
    page_diagnostics = False
    rules = "uid:123\nname:blocked"
    def __init__(self): self.events = []; self.pages = []
    def config(self): return self.enabled, self.rules, self.paragraphs, self.page_diagnostics
    def event(self, kind, removed=0): self.events.append((kind, removed))
    def page(self, *values): self.pages.append(values)


class PhoneFilterTests(unittest.TestCase):
    def paragraph_payload(self):
        return {"Result": 0, "Data": {"DataList": [
            {"Id": 11, "RootReviewId": 11, "UserId": 789, "UserName": "me", "ReviewType": 1, "ShowType": 51, "ReviewCount": 1, "Content": "MY_ROOT"},
            {"Id": 12, "RootReviewId": 11, "UserId": 123, "UserName": "blocked", "ReviewType": 2, "Content": "BLOCKED_REPLY", "ImageDetail": "private_image"},
            {"Id": 13, "RootReviewId": 13, "UserId": 456, "UserName": "other", "ReviewType": 1, "ReviewCount": 0, "Content": "OTHER_ROOT"}],
            "TotalCount": 3, "TextCount": 3, "NextCursor": "KEEP_CURSOR"}}

    def test_blocked_reply_preserves_own_root_and_other_root(self):
        payload = self.paragraph_payload()
        self.assertEqual(phone.filter_paragraph_rows(payload, set(), {"123"}), 1)
        data = payload["Data"]
        self.assertEqual([r["Id"] for r in data["DataList"]], [11, 13])
        self.assertEqual(data["DataList"][0]["Content"], "MY_ROOT")
        self.assertEqual(data["DataList"][0]["ReviewCount"], 0)
        self.assertEqual(data["NextCursor"], "KEEP_CURSOR")
        self.assertEqual(data["TotalCount"], 2)
        self.assertNotIn("private_image", json.dumps(payload))

    def test_blocked_root_removes_whole_thread_even_out_of_order(self):
        payload = self.paragraph_payload()
        payload["Data"]["DataList"][0]["UserId"] = 123
        payload["Data"]["DataList"][1]["UserId"] = 789
        payload["Data"]["DataList"].reverse()
        self.assertEqual(phone.filter_paragraph_rows(payload, set(), {"123"}), 2)
        self.assertEqual([r["Id"] for r in payload["Data"]["DataList"]], [13])

    def test_reference_to_blocked_user_does_not_remove_my_root(self):
        payload = self.paragraph_payload()
        root = payload["Data"]["DataList"][0]
        root.update(RelatedUserId=123, RelatedUser="blocked", RefferContent="blocked", Content="blocked")
        self.assertEqual(phone.filter_paragraph_rows(payload, {"blocked"}, {"123"}), 1)
        self.assertEqual(payload["Data"]["DataList"][0]["Id"], 11)

    def test_paragraph_pagination_larger_total_is_preserved(self):
        payload = self.paragraph_payload(); payload["Data"]["TotalCount"] = 100
        phone.filter_paragraph_rows(payload, set(), {"123"})
        self.assertEqual(payload["Data"]["TotalCount"], 100)

    def test_blocked_root_cache_expires_on_rule_change(self):
        bridge = Bridge(); addon = phone.PhoneFilter(bridge); addon.refresh()
        payload = self.paragraph_payload(); payload["Data"]["DataList"][0]["UserId"] = 123
        phone.filter_paragraph_rows(payload, addon.names, addon.uids, addon.blocked_roots)
        orphan = {"Result": 0, "Data": {"DataList": [{"Id": 25, "RootReviewId": 11, "UserId": 456}]}}
        self.assertEqual(phone.filter_paragraph_rows(copy.deepcopy(orphan), addon.names, addon.uids, addon.blocked_roots), 1)
        bridge.rules = "uid:999"; addon.next_config = 0; addon.refresh()
        self.assertEqual(phone.filter_paragraph_rows(orphan, addon.names, addon.uids, addon.blocked_roots), 0)

    def test_paragraph_response_integration(self):
        bridge = Bridge(); addon = phone.PhoneFilter(bridge)
        for route in phone.PARAGRAPH_ROUTES:
            flow = self.flow(path=route)
            body = json.dumps(self.paragraph_payload()).encode()
            flow.response.get_content = lambda strict: body
            addon.response(flow)
            self.assertEqual([r["Id"] for r in json.loads(flow.response.content)["Data"]["DataList"]], [11, 13])
        self.assertIn(("paragraph_filtered", 1), bridge.events)

    def test_paragraph_observation_omits_content_and_other_ids(self):
        payload = {"Data": {"DataList": [{"Id": 555111, "UserId": 222999, "UserName": "PRIVATE_NAME", "Content": "PRIVATE_BODY", "RootReviewId": 555111},
                                         {"Id": 555222, "UserId": 123, "UserName": "blocked", "RootReviewId": 555111}]}}
        before = copy.deepcopy(payload)
        outline = phone.paragraph_outline(payload, {"blocked"}, {"123"})
        self.assertEqual(outline["target_paths"], ["$.Data.DataList[1]"])
        text = json.dumps(outline)
        for secret in ("PRIVATE_NAME", "PRIVATE_BODY", "555111", "222999"):
            self.assertNotIn(secret, text)
        self.assertEqual(payload, before)

    def test_disabled_paragraphs_never_change_response(self):
        bridge = Bridge(); addon = phone.PhoneFilter(bridge)
        bridge.paragraphs = False
        flow = self.flow(path="/argus/api/v2/chapterreview/getparagraphscomments")
        payload = {"Result": 0, "Data": {"DataList": [{"Id": 11, "UserId": 789, "Content": "own comment"},
                                                        {"Id": 12, "UserId": 123, "Content": "blocked reply"}]}}
        body = json.dumps(payload).encode()
        flow.response.content = body
        flow.response.get_content = lambda strict: body
        before_headers = flow.response.headers.copy()
        with patch("builtins.print"):
            addon.response(flow)
        self.assertEqual(flow.response.content, body)
        self.assertEqual(flow.response.headers, before_headers)

    def payload(self):
        return {"Result": 0, "Data": {"MsgList": [
            {"UserInfo": {"FromId": 123, "Name": "renamed"}, "Content": "secret1"},
            {"UserInfo": {"FromId": 456, "Name": "blocked"}, "Content": "secret2"},
            {"UserInfo": {"FromId": 789, "Name": "other"}, "Content": "blocked"},
            {"Content": "blocked"}], "UnRead": 9}}

    def flow(self, host=phone.HOST, path=phone.ROUTE):
        body = json.dumps(self.payload()).encode()
        return SimpleNamespace(request=SimpleNamespace(host=host, pretty_host=host, path=path, method="GET", headers={}),
            response=SimpleNamespace(status_code=200, raw_content=body, content=body,
                headers={"etag": "old"}, get_content=lambda strict: body))

    def test_author_rules_do_not_match_body(self):
        payload = self.payload()
        before = copy.deepcopy(payload)
        self.assertEqual(phone.filter_rows(payload, {"blocked"}, {"123"}), 2)
        self.assertEqual(payload["Data"]["MsgList"], before["Data"]["MsgList"][2:])
        self.assertEqual(payload["Data"]["UnRead"], 9)

    def test_fully_filtered_pages_can_precede_visible_and_terminal_pages(self):
        blocked = {
            "Id": "899", "Type": 2, "Content": "PRIVATE_BODY",
            "UserInfo": {"FromId": 123, "Name": "PRIVATE_NAME", "Image": "PRIVATE_IMAGE"},
            "RefText": "PRIVATE_QUOTE", "ActionUrl": "PRIVATE_URL", "Unknown": "PRIVATE_FIELD",
        }
        visible = {"Id": "860", "Content": "older", "UserInfo": {"FromId": 789}}
        bridge = Bridge()
        addon = phone.PhoneFilter(bridge)
        pages = [[blocked, blocked], [blocked], [blocked, visible], []]
        results = []
        for pg, rows in enumerate(pages, 1):
            flow = self.flow(path=f"{phone.ROUTE}?categoryIds=1&pg={pg}&pz=2")
            body = json.dumps({"Result": 0, "Data": {"MsgList": rows, "UnRead": 7}}).encode()
            flow.response.content = body
            flow.response.get_content = lambda strict: body
            addon.response(flow)
            data = json.loads(flow.response.content)["Data"]
            self.assertEqual(data["UnRead"], 7)
            results.append(data["MsgList"])

        for pg, count in ((1, 2), (2, 1)):
            notice, = results[pg - 1]
            self.assertEqual(notice["Id"], str(-pg))
            self.assertEqual(notice["Type"], 2)
            self.assertEqual(notice["UserInfo"]["FromId"], 0)
            self.assertIn(str(count), notice["Content"])
            self.assertNotIn("PRIVATE", json.dumps(notice))
        self.assertEqual(results[2:], [[visible], []])
        self.assertEqual([n for event, n in bridge.events if event == "filtered"], [2, 1, 1])

    def test_response_rewrite_and_minimal_telemetry(self):
        bridge = Bridge(); addon = phone.PhoneFilter(bridge); flow = self.flow()
        addon.response(flow)
        self.assertEqual(len(json.loads(flow.response.content)["Data"]["MsgList"]), 2)
        self.assertNotIn("etag", flow.response.headers)
        self.assertIn(("filtered", 2), bridge.events)
        self.assertNotIn("secret", repr(bridge.events))

    def test_sender_fallback_never_uses_quoted_or_conflicting_id(self):
        rows = [{"FromId": "123"}, {"UserInfo": {"FromId": 0}, "FromId": 123},
                {"UserInfo": {"FromId": 999}, "FromId": 123},
                {"UserInfo": {"Name": "other"}, "RefId": "123", "RefText": "blocked"},
                {"FromId": True, "RelatedUser": {"FromId": 123}}]
        payload = {"Result": 0, "Data": {"MsgList": rows}}
        self.assertEqual(phone.filter_rows(payload, {"blocked"}, {"123"}), 2)
        self.assertEqual(payload["Data"]["MsgList"], rows[2:])

    def test_failed_heartbeat_and_page_event_do_not_disable_filtering(self):
        class BrokenTelemetry(Bridge):
            page_diagnostics = True
            def event(self, *args): raise RuntimeError("IPC down")
            def page(self, *args): raise RuntimeError("IPC down")
        addon = phone.PhoneFilter(BrokenTelemetry())
        flow = self.flow()
        addon.response(flow)
        self.assertTrue(addon.enabled)
        self.assertEqual(len(json.loads(flow.response.content)["Data"]["MsgList"]), 2)

    def test_cache_changes_only_for_enabled_message_requests_with_rules(self):
        for active, rules, route, method, should_change in [
                (True, "name:blocked", phone.ROUTE, "GET", True),
                (False, "name:blocked", phone.ROUTE, "GET", False),
                (True, "", phone.ROUTE, "GET", False),
                (True, "name:blocked", "/elsewhere", "GET", False),
                (True, "name:blocked", phone.ROUTE, "POST", False)]:
            with self.subTest(active=active, rules=rules, route=route, method=method):
                bridge = Bridge(); bridge.enabled = active; bridge.rules = rules
                addon = phone.PhoneFilter(bridge); flow = self.flow(path=route)
                flow.request.method = method
                defaults = {"if-none-match": "etag", "if-modified-since": "date", "other": "keep"}
                flow.request.headers = dict(defaults)
                addon.request(flow); addon.response(flow)
                self.assertEqual(flow.request.headers, {"other": "keep"} if should_change else defaults)
                self.assertEqual(flow.response.headers.get("cache-control"), "no-store" if should_change else None)

    def test_page_diagnostics_report_only_numbers_and_are_optional(self):
        for enabled in (False, True):
            bridge = Bridge()
            bridge.page_diagnostics = enabled
            addon = phone.PhoneFilter(bridge)
            flow = self.flow(path=phone.ROUTE + "?pg=13&pz=20")
            addon.response(flow)
            flow.response.status_code = 304
            addon.response(flow)
            self.assertEqual(bridge.pages, [(13, 200, 4, 2, 1), (13, 304, -1, 0, -1)] if enabled else [])

    def test_disabled_and_other_endpoints_untouched(self):
        bridge = Bridge(); bridge.enabled = False
        for flow in [self.flow(), self.flow(path="/other"), self.flow(host="unrelated.example")]:
            original = flow.response.content
            phone.PhoneFilter(bridge).response(flow)
            self.assertEqual(flow.response.content, original)

    def test_live_rule_change(self):
        bridge = Bridge(); addon = phone.PhoneFilter(bridge); addon.refresh()
        bridge.rules = "uid:789"; addon.next_config = 0
        flow = self.flow(); addon.response(flow)
        rows = json.loads(flow.response.content)["Data"]["MsgList"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["UserInfo"]["FromId"], 123)

    def test_failed_bridge_fails_open(self):
        class Broken(Bridge):
            def config(self): raise RuntimeError("PRIVATE_EXCEPTION")
        addon = phone.PhoneFilter(Broken()); flow = self.flow()
        original = flow.response.content; addon.response(flow)
        self.assertEqual(flow.response.content, original)

    def test_bridge_rejects_incomplete_reply_but_accepts_older_provider(self):
        bridge = phone.AndroidBridge.__new__(phone.AndroidBridge)
        bridge.uri = object()
        bridge.resolver = Mock()

        class Bundle(dict):
            containsKey = dict.__contains__
            getBoolean = dict.get
            getString = dict.get

        for bad in (None, Bundle(), Bundle(enabled=False), Bundle(rules=""), Bundle(enabled=True, rules=None)):
            with self.subTest(reply=bad):
                bridge.resolver.call.return_value = bad
                with self.assertRaises(ValueError):
                    bridge.config()
        bridge.resolver.call.return_value = Bundle(enabled=False, rules="", paragraphs=False)
        self.assertEqual(bridge.config(), (False, "", False, False))

    def test_intermittent_config_preserves_current_rules_and_picks_up_changes(self):
        bridge = Bridge()
        addon = phone.PhoneFilter(bridge)
        with patch.object(phone.time, "monotonic") as clock, patch("builtins.print") as log:
            clock.return_value = 100
            addon.refresh()
            with patch.object(bridge, "config", side_effect=RuntimeError("private details")) as read:
                for timestamp in (102, 103, 106, 902):
                    clock.return_value = timestamp
                    flow = self.flow()
                    addon.response(flow)
                    self.assertEqual(len(json.loads(flow.response.content)["Data"]["MsgList"]), 2)
                self.assertEqual(read.call_count, 3)
            bridge.rules = "uid:789"
            clock.return_value = 904
            flow = self.flow()
            addon.response(flow)
            rows = json.loads(flow.response.content)["Data"]["MsgList"]
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["UserInfo"]["FromId"], 123)
            self.assertEqual([c.args[0] for c in log.call_args_list], [
                "QDBlocker config unavailable; using last configuration",
                "QDBlocker cached filter applied: removed=2",
                "QDBlocker config connection restored",
            ])

    def test_outage_after_explicit_off_or_clear_never_restores_older_rules(self):
        for enabled, rules in ((False, "uid:123"), (True, "")):
            with self.subTest(enabled=enabled), patch("builtins.print"):
                bridge = Bridge()
                addon = phone.PhoneFilter(bridge)
                addon.refresh()
                bridge.enabled, bridge.rules = enabled, rules
                addon.next_config = 0
                addon.refresh()
                with patch.object(bridge, "config", side_effect=RuntimeError):
                    addon.next_config = 0
                    flow = self.flow()
                    original = flow.response.content
                    addon.response(flow)
                    self.assertEqual(flow.response.content, original)

    def test_first_ready_notification_retried_without_losing_rules(self):
        bridge = Bridge()
        addon = phone.PhoneFilter(bridge)
        with patch.object(phone.time, "monotonic") as clock:
            clock.return_value = 10
            with patch.object(bridge, "event", side_effect=RuntimeError):
                addon.refresh()
            self.assertTrue(addon.enabled)
            clock.return_value = 12
            addon.refresh()
            clock.return_value = 72
            addon.refresh()
            self.assertEqual(bridge.events, [("ready", 0), ("alive", 0)])

    def test_rules_validate_uid_and_bound_count(self):
        names, uids = phone.parse_rules("uid:123\nuid:-4\nuid:0\nname:blocked\nuid:bad")
        self.assertEqual(names, {"blocked"}); self.assertEqual(uids, {"123"})

    def test_error_envelopes_untouched(self):
        payload = self.payload(); payload["Result"] = -3
        before = copy.deepcopy(payload)
        self.assertEqual(phone.filter_rows(payload, {"blocked"}, {"123"}), 0)
        self.assertEqual(payload, before)


if __name__ == "__main__": unittest.main()
