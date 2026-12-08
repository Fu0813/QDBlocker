"""QDBlocker phone filter. No network server, file log, credentials or raw-body storage.

Load using the official PCAPdroid-mitm custom-addon screen. Rules come from
the certificate-pinned Android provider; QDBlocker need not remain foreground.
"""
import json
import re
import time

HOST = "druidv6.if.qidian.com"
ROUTE = "/argus/api/v1/message/pullsocialunreadmessage"
PARAGRAPH_ROUTES = frozenset((
    "/argus/api/v2/chapterreview/getparagraphscomments",
    "/argus/api/v1/chapterreview/getchapterreviewdetail",
    "/argus/api/v1/chapterreview/getparagraphsallimgreviews",
    "/argus/api/v1/chapterreview/getparagraphsaudiocomments",
))


def paragraph_outline(payload, names, uids):
    """Bounded field/relationship observation; no text, URLs or unrelated IDs."""
    fields, rows, matches = [], [], []
    budget = [3000]
    def walk(value, path, depth):
        if depth > 9 or budget[0] <= 0:
            return
        budget[0] -= 1
        if isinstance(value, dict):
            uid = value.get("UserId")
            target = (not isinstance(uid, bool) and isinstance(uid, (str, int)) and str(uid) in uids) or (isinstance(value.get("UserName"), str) and value["UserName"] in names)
            if target and len(matches) < 30:
                matches.append(path)
            if "UserId" in value and ("Id" in value or "RootReviewId" in value) and len(rows) < 35:
                root = value.get("RootReviewId")
                rows.append({"path": path, "target": bool(target), "root_is_self": root == value.get("Id"),
                             "root_is_zero": root in (0, "0"),
                             "flags": {k: value[k] for k in ("Floor", "ShowType", "ReviewType", "IsReplyReview", "Category", "ReviewCount")
                                       if isinstance(value.get(k), int)},
                             "lists": {str(k)[:60]: len(v) for k, v in value.items() if isinstance(v, list)}})
            for k, child in list(value.items())[:120]:
                child_path = path + "." + str(k)[:60]
                if len(fields) < 160 and (depth <= 2 or "[0]" in child_path):
                    fields.append({"path": child_path, "type": type(child).__name__, **({"count": len(child)} if isinstance(child, list) else {})})
                walk(child, child_path, depth + 1)
        elif isinstance(value, list):
            for i, child in enumerate(value[:100]):
                walk(child, path + "[" + str(i) + "]", depth + 1)
    walk(payload, "$", 0)
    return {"fields": fields, "authors": rows, "target_paths": matches}


def parse_rules(text):
    names, uids = set(), set()
    for entry in text.splitlines()[:500]:
        entry = entry.strip()
        if entry.startswith("uid:") and re.fullmatch(r"[1-9][0-9]{0,19}", entry[4:]):
            uids.add(entry[4:])
        elif entry.startswith("name:") and 0 < len(entry[5:]) <= 80:
            names.add(entry[5:])
    return names, uids


def hidden_page_notice(row, removed, page):
    """A local list item for an occupied page; keep its date and display type."""
    # Qidian pages by pg, independently of message IDs. Reserve negative IDs so
    # adjacent notices stay distinct and do not point at an actual message.
    notice = {
        "Id": str(-page), "Readed": 1, "FromId": 0,
        "UserInfo": {"FromId": 0, "Name": "QDBlocker", "Image": ""},
        "Title": "QDBlocker", "TypeDesc": "本地屏蔽提示",
        "Content": f"本页已隐藏 {removed} 条消息，可上滑查看更早的回复。",
        "ContentTitle": "", "RefId": "0", "RefText": "", "RefUrl": "",
        "ActionUrl": "", "UserCenterActionURL": "",
    }
    for key in ("CreateTime", "Type", "SubType", "FormatType", "ContentType", "PushType"):
        if type(row.get(key)) is int:
            notice[key] = row[key]
    return notice


def message_sender(row):
    if not isinstance(row, dict):
        return None, None
    author = row.get("UserInfo")
    author = author if isinstance(author, dict) else {}
    # Both fields describe the sender on this route. Prefer the more specific
    # nested sender when both IDs exist. Never inspect quoted or related users.
    uid = numeric_id(author.get("FromId")) or numeric_id(row.get("FromId"))
    name = author.get("Name")
    return uid, name if isinstance(name, str) and name else None


def filter_rows(payload, names, uids, page=1, stats=None):
    if not isinstance(payload, dict) or type(payload.get("Result")) is not int or payload["Result"] != 0:
        return 0
    data = payload.get("Data")
    if not isinstance(data, dict) or not isinstance(data.get("MsgList"), list):
        return 0

    original = data["MsgList"]
    kept = []
    missing_author = 0
    for row in original:
        uid, name = message_sender(row)
        if uid is None and name is None:
            missing_author += 1
        if uid not in uids and name not in names:
            kept.append(row)
    removed = len(original) - len(kept)
    if stats is not None:
        stats.update(received=len(original), missing_author=missing_author)
    if removed:
        # A truly empty upstream page ends pagination. An occupied page that
        # became empty locally must let the reader request its next page.
        data["MsgList"] = kept or [hidden_page_notice(original[0], removed, page)]
    return removed


def numeric_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value)
    return text if re.fullmatch(r"[1-9][0-9]{0,19}", text) else None


def paragraph_author_blocked(row, names, uids):
    return numeric_id(row.get("UserId")) in uids or (isinstance(row.get("UserName"), str) and row["UserName"] in names)


def filter_paragraph_rows(payload, names, uids, blocked_roots=None):
    """Observed flat DataList: root has RootReviewId == Id; replies point to it.

    A blocked reply never blacklists its parent. Removing a blocked root also
    removes its attached replies, even if the reply precedes the root in a page.
    """
    if not isinstance(payload, dict) or type(payload.get("Result")) is not int or payload["Result"] != 0:
        return 0
    data = payload.get("Data")
    if not isinstance(data, dict) or not isinstance(data.get("DataList"), list):
        return 0
    original = data["DataList"]
    roots = blocked_roots if blocked_roots is not None else set()
    for row in original:
        if not isinstance(row, dict):
            continue
        own_id = numeric_id(row.get("Id"))
        if (own_id is not None and numeric_id(row.get("RootReviewId")) == own_id
                and paragraph_author_blocked(row, names, uids)):
            roots.add(own_id)

    kept, removed_replies = [], {}
    for row in original:
        if not isinstance(row, dict) or numeric_id(row.get("Id")) is None:
            kept.append(row)
            continue
        own_id, root = numeric_id(row.get("Id")), numeric_id(row.get("RootReviewId"))
        if paragraph_author_blocked(row, names, uids) or (root is not None and root in roots):
            if root is not None and root != own_id:
                removed_replies.setdefault(root, set()).add(own_id)
        else:
            kept.append(row)

    removed = len(original) - len(kept)
    if not removed:
        return 0
    for row in kept:
        if not isinstance(row, dict):
            continue
        own_id = numeric_id(row.get("Id"))
        count = row.get("ReviewCount")
        if own_id is not None and numeric_id(row.get("RootReviewId")) == own_id and type(count) is int:
            row["ReviewCount"] = max(0, count - len(removed_replies.get(own_id, ())))
    data["DataList"] = kept
    # Only adjust whole-page counters when the original count exactly described
    # this returned list. Preserve server cursors and larger historical totals.
    for key in ("TotalCount", "TextCount"):
        if type(data.get(key)) is int and data[key] == len(original):
            data[key] = len(kept)
    return removed


class AndroidBridge:
    def __init__(self):
        from java import jclass
        self.Bundle = jclass("android.os.Bundle")
        self.uri = jclass("android.net.Uri").parse("content://com.haoyang.qdblocker.probe")
        context = jclass("com.chaquo.python.Python").getPlatform().getApplication()
        self.resolver = context.getContentResolver()

    def config(self):
        bundle = self.resolver.call(self.uri, "network_config", None, None)
        if bundle is None or not bundle.containsKey("enabled") or not bundle.containsKey("rules"):
            raise ValueError("Incomplete filter configuration")
        rules = bundle.getString("rules")
        if rules is None:
            raise ValueError("Missing filter rules")
        return (bundle.getBoolean("enabled", False), str(rules),
                bundle.getBoolean("paragraphs", True), bundle.getBoolean("page_diagnostics", False))

    def event(self, kind, removed=0):
        bundle = self.Bundle()
        bundle.putString("kind", kind)
        bundle.putInt("removed", removed)
        if self.resolver.call(self.uri, "network_event", None, bundle) is None:
            raise RuntimeError("Event was not acknowledged")

    def page(self, page, status, received, removed, missing_author):
        bundle = self.Bundle()
        for key, value in (("page", page), ("status", status), ("received", received),
                           ("removed", removed), ("missing_author", missing_author)):
            bundle.putInt(key, value)
        self.resolver.call(self.uri, "network_page", None, bundle)


class PhoneFilter:
    def __init__(self, bridge=None):
        self.bridge = bridge
        self.next_config = 0
        self.next_alive = 0
        self.has_config = False
        self.config_unavailable = False
        self.reported_cached_filter = False
        self.ready_sent = False
        self.enabled = False
        self.names, self.uids = set(), set()
        self.paragraphs = True
        self.page_diagnostics = False
        self.blocked_roots = set()
        self.roots_expire = 0
        self.next_diagnostic = {}
        self.observed_paragraph_routes = set()

    def diagnostic(self, kind):
        now = time.monotonic()
        self.refresh()
        if not self.config_unavailable and self.bridge is not None and now >= self.next_diagnostic.get(kind, 0):
            self.next_diagnostic[kind] = now + 30
            try:
                self.bridge.event(kind)
            except Exception:
                pass

    def client_connected(self, client):
        now = time.monotonic()
        if now >= self.next_diagnostic.get("client_seen", 0):
            self.next_diagnostic["client_seen"] = now + 30
            print("QDBlocker local proxy accepted a connection")

    def server_connect_error(self, data):
        print("QDBlocker upstream connection error")

    def tls_established_client(self, data):
        if (data.context.client.sni or data.context.server.sni or "").lower().rstrip(".") == HOST:
            self.diagnostic("tls_ready")

    def tls_failed_client(self, data):
        if (data.context.client.sni or data.context.server.sni or "").lower().rstrip(".") == HOST:
            self.diagnostic("tls_failed")

    def error(self, flow):
        if getattr(flow.request, "pretty_host", flow.request.host).lower().rstrip(".") == HOST:
            self.diagnostic("upstream_failed")

    def request(self, flow):
        if (getattr(flow.request, "pretty_host", flow.request.host).lower().rstrip(".") == HOST
                and flow.request.path.split("?", 1)[0].lower() == ROUTE):
            self.diagnostic("message_request")
            if self.enabled and (self.names or self.uids) and flow.request.method == "GET":
                # A 304 can resurrect the reader's pre-filter HTTP cache.
                for key in ("if-none-match", "if-modified-since"):
                    flow.request.headers.pop(key, None)

    def log_config_state(self, kind, message):
        now = time.monotonic()
        if now >= self.next_diagnostic.get(kind, 0):
            self.next_diagnostic[kind] = now + 30
            print(message)

    def refresh(self):
        now = time.monotonic()
        if now < self.next_config:
            return
        self.next_config = now + 2
        try:
            if self.bridge is None:
                self.bridge = AndroidBridge()
            enabled, rules, paragraphs, page_diagnostics = self.bridge.config()
            names, uids = parse_rules(rules)
        except Exception:
            # Only a complete provider reply may replace this process's current rules.
            # A new proxy process starts disabled until its first successful read.
            if not self.config_unavailable:
                message = "using last configuration" if self.has_config else "waiting for initial configuration"
                self.log_config_state("config_down", "QDBlocker config unavailable; " + message)
            self.config_unavailable = True
            return
        if (names, uids) != (self.names, self.uids) or self.enabled != enabled or now >= self.roots_expire:
            self.blocked_roots.clear()
            self.roots_expire = now + 900
        self.names, self.uids = names, uids
        self.enabled, self.paragraphs, self.page_diagnostics = enabled, paragraphs, page_diagnostics
        self.has_config = True
        if self.config_unavailable:
            self.log_config_state("config_up", "QDBlocker config connection restored")
            self.config_unavailable = False
            self.reported_cached_filter = False
        if now >= self.next_alive:
            try:
                self.bridge.event("alive" if self.ready_sent else "ready")
                self.ready_sent = True
            except Exception:
                pass  # Telemetry failures do not invalidate successfully read rules.
            self.next_alive = now + (60 if self.ready_sent else 2)

    def running(self):
        print("QDBlocker rule-cache v1 loaded")
        self.refresh()

    def response(self, flow):
        request = flow.request
        host = getattr(request, "pretty_host", request.host).lower().rstrip(".")
        route = request.path.split("?", 1)[0].lower()
        paragraph = route in PARAGRAPH_ROUTES
        if host != HOST or (route != ROUTE and not paragraph):
            return
        self.refresh()
        if not self.enabled:
            return
        status = flow.response.status_code
        page = 0
        stats = None
        if not paragraph:
            match = re.search(r"[?&]pg=([1-9][0-9]{0,8})(?:&|$)", request.path)
            page = int(match.group(1)) if match else 0
            if self.page_diagnostics and not self.config_unavailable:
                stats = {"received": -1, "missing_author": -1}
            if status == 200 and (self.names or self.uids) and request.method == "GET":
                flow.response.headers["cache-control"] = "no-store"
        removed = 0
        try:
            if status != 200:
                return
            body = flow.response.get_content(strict=False) or b""
            if len(body) > 2_000_000:
                return
            payload = json.loads(body)
            if paragraph:
                if not self.paragraphs:
                    return
                if len(self.blocked_roots) > 512 or time.monotonic() >= self.roots_expire:
                    self.blocked_roots.clear()
                    self.roots_expire = time.monotonic() + 900
                removed = filter_paragraph_rows(payload, self.names, self.uids, self.blocked_roots)
            else:
                removed = filter_rows(payload, self.names, self.uids, page or 1, stats)
            if removed:
                flow.response.content = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                for header in ("etag", "content-md5", "digest"):
                    flow.response.headers.pop(header, None)
                if self.config_unavailable:
                    if not self.reported_cached_filter:
                        self.log_config_state("cached_filter", f"QDBlocker cached filter applied: removed={removed}")
                        self.reported_cached_filter = True
                else:
                    try:
                        self.bridge.event("paragraph_filtered" if paragraph else "filtered", removed)
                    except Exception:
                        pass
        except (ValueError, UnicodeError):
            pass
        finally:
            if stats is not None:
                try:
                    self.bridge.page(page, status, stats["received"], removed, stats["missing_author"])
                except Exception:
                    pass


addons = [PhoneFilter()]
