"use strict";

const path = require("path");
const { callPython } = require("./python-bridge");

function getExtensionPath() {
  return path.resolve(__dirname, "..");
}

const HARNESS = `
import sys, json, os, traceback, warnings
from pathlib import Path

warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL 1.1.1+")

raw = sys.stdin.read() or "{}"
ext_root = os.environ.get("MOADE_EXTENSION_ROOT", "")
if ext_root:
    try:
        from dotenv import load_dotenv
        env_path = Path(ext_root) / ".env"
        if env_path.exists():
            load_dotenv(env_path)
    except Exception:
        pass

from box_sdk_gen import BoxClient, BoxDeveloperTokenAuth
from box_sdk_gen.box.jwt_auth import BoxJWTAuth, JWTConfig
from box_sdk_gen.managers.folders import CreateFolderParent
from box_sdk_gen.managers.shared_links_files import (
    AddShareLinkToFileSharedLink,
    AddShareLinkToFileSharedLinkPermissionsField,
)


def _serialize(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _serialize(val) for key, val in value.items()}
    if hasattr(value, "to_dict"):
        try:
            return _serialize(value.to_dict())
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        out = {}
        for key, val in value.__dict__.items():
            if key.startswith("_"):
                continue
            out[key] = _serialize(val)
        return out
    return str(value)


def _load_box_config_file(config_path):
    data = json.loads(Path(config_path).expanduser().read_text())
    settings = data.get("boxAppSettings", {})
    app_auth = settings.get("appAuth", {})
    return {
        "client_id": settings.get("clientID") or data.get("clientID"),
        "client_secret": settings.get("clientSecret") or data.get("clientSecret"),
        "enterprise_id": data.get("enterpriseID") or data.get("enterpriseId"),
        "jwt_key_id": app_auth.get("publicKeyID") or data.get("publicKeyID"),
        "private_key": app_auth.get("privateKey") or data.get("privateKey"),
        "private_key_passphrase": app_auth.get("passphrase") or data.get("privateKeyPassphrase") or "",
    }


def _build_auth():
    mode = (os.getenv("BOX_AUTH_MODE") or "jwt").strip().lower()
    if mode == "developer_token":
        token = (os.getenv("BOX_DEVELOPER_TOKEN") or "").strip()
        if not token:
            raise ValueError("Developer token mode requires BOX_DEVELOPER_TOKEN")
        return BoxDeveloperTokenAuth(token)

    cfg = {}
    config_path = (os.getenv("BOX_CONFIG_PATH") or "").strip()
    if config_path:
        cfg.update(_load_box_config_file(config_path))

    env_map = {
        "client_id": "BOX_CLIENT_ID",
        "client_secret": "BOX_CLIENT_SECRET",
        "enterprise_id": "BOX_ENTERPRISE_ID",
        "jwt_key_id": "BOX_JWT_KEY_ID",
        "private_key_passphrase": "BOX_JWT_PRIVATE_KEY_PASSPHRASE",
    }
    for key, env_name in env_map.items():
        value = (os.getenv(env_name) or "").strip()
        if value:
            cfg[key] = value

    private_key_path = (os.getenv("BOX_JWT_PRIVATE_KEY_PATH") or "").strip()
    if private_key_path:
        cfg["private_key"] = Path(private_key_path).expanduser().read_text()

    required = ["client_id", "client_secret", "enterprise_id", "jwt_key_id", "private_key"]
    missing = [key for key in required if not cfg.get(key)]
    if missing:
        raise ValueError("JWT mode missing required Box settings: " + ", ".join(missing))

    return BoxJWTAuth(
        JWTConfig(
            client_id=cfg["client_id"],
            client_secret=cfg["client_secret"],
            enterprise_id=cfg["enterprise_id"],
            jwt_key_id=cfg["jwt_key_id"],
            private_key=cfg["private_key"],
            private_key_passphrase=cfg.get("private_key_passphrase", ""),
        )
    )


def _dispatch(client, method, args, kwargs):
    if method == "list_folder":
        folder_id = kwargs.get("folder_id", args[0] if args else "0")
        limit = kwargs.get("limit", 100)
        items = client.folders.get_folder_items(folder_id, limit=int(limit) or 100, offset=0)
        return getattr(items, "entries", []) or []
    if method == "get_current_user":
        return client.users.get_user_me()
    if method == "search":
        query = kwargs.get("query", args[0] if args else "")
        limit = kwargs.get("limit", 20)
        result = client.search.search_for_content(query=query, limit=int(limit) or 20, offset=0)
        return getattr(result, "entries", []) or []
    if method == "list_events":
        stream_position = kwargs.get("stream_position", args[0] if args else "now")
        limit = kwargs.get("limit", 500)
        return client.events.get_events(stream_position=stream_position, limit=int(limit) or 500)
    if method == "create_folder":
        name = kwargs.get("name", args[0] if args else None)
        parent_id = kwargs.get("parent_id", "0")
        return client.folders.create_folder(name, CreateFolderParent(id=parent_id))
    if method == "create_shared_link":
        file_id = kwargs.get("file_id", args[0] if args else None)
        access = kwargs.get("access", "open")
        return client.shared_links_files.add_share_link_to_file(
            file_id,
            "id,name,shared_link",
            shared_link=AddShareLinkToFileSharedLink(
                access=access,
                permissions=AddShareLinkToFileSharedLinkPermissionsField(
                    can_download=True, can_preview=True, can_edit=False,
                ),
            ),
        )
    if method == "health_check":
        current_user = client.users.get_user_me()
        root_items = client.folders.get_folder_items("0", limit=1, offset=0)
        return {
            "ok": True,
            "checks": {
                "current_user": {"ok": True, "result": _serialize(current_user)},
                "root_list": {
                    "ok": True,
                    "result": {
                        "folder_id": "0",
                        "items": _serialize(getattr(root_items, "entries", []) or []),
                    },
                },
            },
        }
    raise ValueError(f"Unknown method: {method!r}")


try:
    payload = json.loads(raw)
    method = payload.get("method")
    if method == "__ping__":
        print(json.dumps({"status": "ok"})); sys.exit(0)
    args = payload.get("args", []) or []
    kwargs = payload.get("kwargs", {}) or {}
    client = BoxClient(_build_auth())
    result = _dispatch(client, method, args, kwargs)
    print(json.dumps(_serialize(result), default=str))
except Exception as e:
    print(json.dumps({"error": str(e), "traceback": traceback.format_exc()}), file=sys.stderr)
    sys.exit(1)
`;

async function callBox(method, { args = [], kwargs = {}, timeout = 30000 } = {}) {
  const extensionPath = getExtensionPath();
  return callPython({
    harness: HARNESS,
    payload: { method, args, kwargs },
    env: { MOADE_EXTENSION_ROOT: extensionPath },
    cwd: extensionPath,
    timeout,
    label: "box",
  });
}

async function listFolder(folderId = "0", limit = 100) {
  return callBox("list_folder", { kwargs: { folder_id: folderId, limit } });
}

async function getCurrentUser() {
  return callBox("get_current_user");
}

async function healthCheck() {
  return callBox("health_check", { timeout: 10000 });
}

async function isAvailable() {
  try {
    const status = await healthCheck();
    return !!(status && status.ok);
  } catch {
    return false;
  }
}

async function createFolder(name, parentId = "0") {
  return callBox("create_folder", { kwargs: { name, parent_id: parentId } });
}

async function search(query, limit = 20) {
  return callBox("search", { kwargs: { query, limit } });
}

async function createSharedLink(fileId, access = "open") {
  return callBox("create_shared_link", { kwargs: { file_id: fileId, access } });
}

async function listEvents(streamPosition = "now", limit = 500) {
  return callBox("list_events", {
    kwargs: { stream_position: streamPosition, limit },
  });
}

module.exports = {
  listFolder,
  createFolder,
  search,
  createSharedLink,
  listEvents,
  getCurrentUser,
  healthCheck,
  isAvailable,
};
