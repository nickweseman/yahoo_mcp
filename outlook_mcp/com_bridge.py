"""Single-threaded STA COM bridge to Classic Outlook (strictly read + draft-only).

Safety guarantees:
- Only mailboxes in `allowed_accounts` are ever listed, searched, read, flagged, or drafted.
- `MailItem.Send()`, `Delete()`, and user-triggered `Move()` do NOT exist in this module.
- All COM calls execute on a dedicated STA thread with a bounded per-call timeout so a
  modal Outlook dialog cannot hang the HTTP server indefinitely.
"""

from __future__ import annotations

import concurrent.futures
import queue
import threading
from datetime import datetime
from typing import Any, Callable

OL_FOLDER_INBOX = 6
OL_FOLDER_DRAFTS = 16
OL_MARK_AS_TASK_NONE = 0
OL_FLAG_MARKED = 2


def _iso_dt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    try:
        return str(value)
    except Exception:
        return None


def _is_local_only_folder(name: str) -> bool:
    return "(this computer only)" in name.lower()


class OutlookComBridge:
    """Thread-safe STA worker bridge for Classic Outlook COM automation."""

    def __init__(
        self,
        allowed_accounts: frozenset[str],
        timeout_seconds: float = 30.0,
        test_only_skip_worker: bool = False,
    ) -> None:
        if not allowed_accounts:
            raise ValueError("allowed_accounts must not be empty.")
        self.allowed_accounts = frozenset(a.lower() for a in allowed_accounts)
        self.timeout_seconds = timeout_seconds
        self._queue: queue.Queue[tuple[Callable[[Any], Any], concurrent.futures.Future[Any]] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        if not test_only_skip_worker:
            self._thread = threading.Thread(
                target=self._sta_loop,
                name="outlook-com-sta",
                daemon=True,
            )
            self._thread.start()

    def close(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._queue.put(None)
            self._thread.join(timeout=5.0)

    def _sta_loop(self) -> None:
        import pythoncom  # type: ignore[import-untyped]
        import win32com.client  # type: ignore[import-untyped]

        pythoncom.CoInitialize()
        try:
            outlook_app = None
            while True:
                item = self._queue.get()
                if item is None:
                    break
                fn, fut = item
                if fut.cancelled():
                    continue
                try:
                    if outlook_app is None:
                        outlook_app = win32com.client.Dispatch("Outlook.Application")
                    # Touch Session to verify Outlook is responsive; reconnect once if stale.
                    try:
                        _ = outlook_app.Session
                    except Exception:
                        outlook_app = win32com.client.Dispatch("Outlook.Application")
                    result = fn(outlook_app)
                    fut.set_result(result)
                except Exception as exc:
                    fut.set_exception(exc)
        finally:
            pythoncom.CoUninitialize()

    def _run(self, fn: Callable[[Any], Any]) -> Any:
        if self._thread is None or not self._thread.is_alive():
            raise RuntimeError("Outlook COM worker thread is not running.")
        fut: concurrent.futures.Future[Any] = concurrent.futures.Future()
        self._queue.put((fn, fut))
        try:
            return fut.result(timeout=self.timeout_seconds)
        except concurrent.futures.TimeoutError as exc:
            fut.cancel()
            raise TimeoutError(
                f"Classic Outlook COM call timed out after {self.timeout_seconds:.0f}s "
                "(Outlook may be showing a modal dialog or frozen)."
            ) from exc

    def _require_allowed(self, account: str) -> str:
        norm = account.strip().lower()
        if norm not in self.allowed_accounts:
            raise ValueError(
                f"Account '{account}' is not in the configured Yahoo allowlist."
            )
        return norm

    def _find_store(self, mapi: Any, account_email: str) -> Any:
        target = self._require_allowed(account_email)
        for store in mapi.Stores:
            display = str(getattr(store, "DisplayName", "")).strip().lower()
            if display == target:
                return store
        raise ValueError(
            f"Allowlisted account '{target}' was not found among Classic Outlook stores. "
            "Ensure Classic Outlook is open and the account is signed in."
        )

    def _find_send_account(self, mapi: Any, account_email: str) -> Any | None:
        target = account_email.lower()
        for acc in mapi.Accounts:
            smtp = str(getattr(acc, "SmtpAddress", "")).strip().lower()
            display = str(getattr(acc, "DisplayName", "")).strip().lower()
            if smtp == target or display == target:
                return acc
        return None

    def _resolve_draft_folder(self, store: Any) -> Any:
        """Find the server-synced Draft/Drafts folder for a Yahoo IMAP store."""
        root = store.GetRootFolder()
        # Prefer explicit server-side "Draft" or "Drafts" (skip local-only folders).
        for folder in root.Folders:
            name = str(getattr(folder, "Name", "")).strip()
            if _is_local_only_folder(name):
                continue
            if name.lower() in ("draft", "drafts"):
                return folder

        # Fallback to store default Drafts folder if not local-only.
        try:
            default_drafts = store.GetDefaultFolder(OL_FOLDER_DRAFTS)
            name = str(getattr(default_drafts, "Name", "")).strip()
            if default_drafts is not None and not _is_local_only_folder(name):
                return default_drafts
        except Exception:
            pass

        raise RuntimeError(
            f"Could not find a server-synced Draft/Drafts folder for store '{store.DisplayName}'."
        )

    def _resolve_folder(self, store: Any, folder_name: str) -> Any:
        wanted = folder_name.strip().lower()
        root = store.GetRootFolder()
        if wanted in ("", "inbox"):
            try:
                return store.GetDefaultFolder(OL_FOLDER_INBOX)
            except Exception:
                pass
        if wanted in ("draft", "drafts"):
            return self._resolve_draft_folder(store)

        # Depth-first case-insensitive search by folder name or relative path.
        stack: list[tuple[Any, str]] = [(f, str(f.Name)) for f in root.Folders]
        while stack:
            folder, rel_path = stack.pop(0)
            fname = str(folder.Name).strip().lower()
            if fname == wanted or rel_path.lower() == wanted:
                return folder
            for child in folder.Folders:
                stack.append((child, f"{rel_path}/{child.Name}"))

        raise ValueError(f"Folder '{folder_name}' not found in account '{store.DisplayName}'.")

    # ---- Public read + draft-only operations ----

    def list_accounts(self) -> list[dict[str, Any]]:
        def _op(app: Any) -> list[dict[str, Any]]:
            mapi = app.GetNamespace("MAPI")
            found: list[dict[str, Any]] = []
            for store in mapi.Stores:
                display = str(getattr(store, "DisplayName", "")).strip()
                if display.lower() not in self.allowed_accounts:
                    continue
                draft_folder_name: str | None = None
                try:
                    draft_folder_name = str(self._resolve_draft_folder(store).Name)
                except Exception:
                    draft_folder_name = None
                found.append(
                    {
                        "account": display.lower(),
                        "display_name": display,
                        "drafts_folder": draft_folder_name,
                    }
                )
            return found

        return self._run(_op)

    def list_folders(self, account: str) -> list[dict[str, Any]]:
        norm = self._require_allowed(account)

        def _op(app: Any) -> list[dict[str, Any]]:
            mapi = app.GetNamespace("MAPI")
            store = self._find_store(mapi, norm)
            root = store.GetRootFolder()
            results: list[dict[str, Any]] = []

            def _walk(parent: Any, prefix: str) -> None:
                for folder in parent.Folders:
                    name = str(getattr(folder, "Name", ""))
                    path = f"{prefix}/{name}" if prefix else name
                    try:
                        total = int(folder.Items.Count)
                    except Exception:
                        total = -1
                    try:
                        unread = int(folder.UnReadItemCount)
                    except Exception:
                        unread = -1
                    results.append({"name": name, "path": path, "total": total, "unread": unread})
                    if folder.Folders.Count > 0:
                        _walk(folder, path)

            _walk(root, "")
            return results

        return self._run(_op)

    def search_messages(
        self,
        query: str = "",
        account: str | None = None,
        folder: str = "Inbox",
        limit: int = 20,
        unread_only: bool = False,
    ) -> list[dict[str, Any]]:
        capped_limit = max(1, min(int(limit), 100))
        if account is not None:
            target_accounts = [self._require_allowed(account)]
        else:
            target_accounts = sorted(self.allowed_accounts)
        needle = query.strip().lower()

        def _op(app: Any) -> list[dict[str, Any]]:
            mapi = app.GetNamespace("MAPI")
            matches: list[dict[str, Any]] = []
            for acct in target_accounts:
                try:
                    store = self._find_store(mapi, acct)
                except ValueError:
                    if account is not None:
                        raise
                    continue
                try:
                    fld = self._resolve_folder(store, folder)
                except ValueError:
                    if account is not None:
                        raise
                    continue

                items = fld.Items
                try:
                    items.Sort("[ReceivedTime]", True)
                except Exception:
                    pass

                # Bound scan per folder so huge 25-year archives stay fast.
                scanned = 0
                max_scan = 2000
                for item in items:
                    if len(matches) >= capped_limit or scanned >= max_scan:
                        break
                    scanned += 1
                    try:
                        if getattr(item, "Class", None) != 43:  # olMail = 43
                            continue
                        is_unread = bool(getattr(item, "UnRead", False))
                        if unread_only and not is_unread:
                            continue
                        subject = str(getattr(item, "Subject", "") or "")
                        sender_name = str(getattr(item, "SenderName", "") or "")
                        sender_email = str(getattr(item, "SenderEmailAddress", "") or "")
                        if needle:
                            haystack = f"{subject}\n{sender_name}\n{sender_email}".lower()
                            if needle not in haystack:
                                body_preview = str(getattr(item, "Body", "") or "")[:4000].lower()
                                if needle not in body_preview:
                                    continue
                        body_snippet = str(getattr(item, "Body", "") or "").strip()[:240]
                        matches.append(
                            {
                                "account": acct,
                                "folder": str(fld.Name),
                                "entry_id": str(item.EntryID),
                                "subject": subject,
                                "sender_name": sender_name,
                                "sender_email": sender_email,
                                "received_time": _iso_dt(getattr(item, "ReceivedTime", None)),
                                "unread": is_unread,
                                "flagged": int(getattr(item, "FlagStatus", 0) or 0) == OL_FLAG_MARKED,
                                "snippet": body_snippet,
                            }
                        )
                    except Exception:
                        continue

            matches.sort(key=lambda m: m.get("received_time") or "", reverse=True)
            return matches[:capped_limit]

        return self._run(_op)

    def read_message(self, account: str, entry_id: str) -> dict[str, Any]:
        norm = self._require_allowed(account)

        def _op(app: Any) -> dict[str, Any]:
            mapi = app.GetNamespace("MAPI")
            store = self._find_store(mapi, norm)
            item = mapi.GetItemFromID(entry_id, store.StoreID)
            attachments: list[dict[str, Any]] = []
            try:
                for att in item.Attachments:
                    attachments.append(
                        {
                            "filename": str(getattr(att, "FileName", "")),
                            "size_bytes": int(getattr(att, "Size", 0)),
                        }
                    )
            except Exception:
                pass
            return {
                "account": norm,
                "entry_id": str(item.EntryID),
                "subject": str(getattr(item, "Subject", "") or ""),
                "sender_name": str(getattr(item, "SenderName", "") or ""),
                "sender_email": str(getattr(item, "SenderEmailAddress", "") or ""),
                "to": str(getattr(item, "To", "") or ""),
                "cc": str(getattr(item, "CC", "") or ""),
                "received_time": _iso_dt(getattr(item, "ReceivedTime", None)),
                "unread": bool(getattr(item, "UnRead", False)),
                "flagged": int(getattr(item, "FlagStatus", 0) or 0) == OL_FLAG_MARKED,
                "attachments": attachments,
                "body": str(getattr(item, "Body", "") or ""),
            }

        return self._run(_op)

    def set_message_flags(
        self,
        account: str,
        entry_id: str,
        unread: bool | None = None,
        flagged: bool | None = None,
    ) -> dict[str, Any]:
        norm = self._require_allowed(account)
        if unread is None and flagged is None:
            raise ValueError("Specify at least one of 'unread' or 'flagged'.")

        def _op(app: Any) -> dict[str, Any]:
            mapi = app.GetNamespace("MAPI")
            store = self._find_store(mapi, norm)
            item = mapi.GetItemFromID(entry_id, store.StoreID)
            if unread is not None:
                item.UnRead = bool(unread)
            if flagged is not None:
                item.FlagStatus = OL_FLAG_MARKED if flagged else OL_MARK_AS_TASK_NONE
            item.Save()
            return {
                "account": norm,
                "entry_id": str(item.EntryID),
                "unread": bool(item.UnRead),
                "flagged": int(getattr(item, "FlagStatus", 0) or 0) == OL_FLAG_MARKED,
            }

        return self._run(_op)

    def create_draft(
        self,
        account: str,
        to: str,
        subject: str,
        body: str,
        cc: str = "",
        bcc: str = "",
    ) -> dict[str, Any]:
        norm = self._require_allowed(account)

        def _op(app: Any) -> dict[str, Any]:
            mapi = app.GetNamespace("MAPI")
            store = self._find_store(mapi, norm)
            draft_folder = self._resolve_draft_folder(store)
            draft = draft_folder.Items.Add("IPM.Note")
            send_acc = self._find_send_account(mapi, norm)
            if send_acc is not None:
                draft.SendUsingAccount = send_acc
            draft.To = to
            if cc:
                draft.CC = cc
            if bcc:
                draft.BCC = bcc
            draft.Subject = subject
            draft.Body = body
            draft.Save()
            return {
                "sent": False,
                "saved_to_drafts": True,
                "account": norm,
                "drafts_folder": str(draft_folder.Name),
                "entry_id": str(draft.EntryID),
                "subject": str(draft.Subject),
            }

        return self._run(_op)

    def create_reply_draft(
        self,
        account: str,
        entry_id: str,
        body: str,
        reply_all: bool = False,
    ) -> dict[str, Any]:
        norm = self._require_allowed(account)

        def _op(app: Any) -> dict[str, Any]:
            mapi = app.GetNamespace("MAPI")
            store = self._find_store(mapi, norm)
            draft_folder = self._resolve_draft_folder(store)
            orig = mapi.GetItemFromID(entry_id, store.StoreID)
            reply = orig.ReplyAll() if reply_all else orig.Reply()
            send_acc = self._find_send_account(mapi, norm)
            if send_acc is not None:
                reply.SendUsingAccount = send_acc
            existing_body = str(getattr(reply, "Body", "") or "")
            reply.Body = f"{body}\r\n\r\n{existing_body}" if existing_body else body
            reply.Save()
            # Ensure the saved draft resides in this Yahoo store's server-synced Draft folder.
            if getattr(reply.Parent, "StoreID", None) != store.StoreID:
                reply = reply.Move(draft_folder)
            return {
                "sent": False,
                "saved_to_drafts": True,
                "account": norm,
                "drafts_folder": str(draft_folder.Name),
                "entry_id": str(reply.EntryID),
                "subject": str(reply.Subject),
                "to": str(getattr(reply, "To", "") or ""),
            }

        return self._run(_op)

    def create_forward_draft(
        self,
        account: str,
        entry_id: str,
        to: str,
        body: str = "",
    ) -> dict[str, Any]:
        norm = self._require_allowed(account)

        def _op(app: Any) -> dict[str, Any]:
            mapi = app.GetNamespace("MAPI")
            store = self._find_store(mapi, norm)
            draft_folder = self._resolve_draft_folder(store)
            orig = mapi.GetItemFromID(entry_id, store.StoreID)
            fwd = orig.Forward()
            send_acc = self._find_send_account(mapi, norm)
            if send_acc is not None:
                fwd.SendUsingAccount = send_acc
            fwd.To = to
            existing_body = str(getattr(fwd, "Body", "") or "")
            if body:
                fwd.Body = f"{body}\r\n\r\n{existing_body}" if existing_body else body
            fwd.Save()
            if getattr(fwd.Parent, "StoreID", None) != store.StoreID:
                fwd = fwd.Move(draft_folder)
            return {
                "sent": False,
                "saved_to_drafts": True,
                "account": norm,
                "drafts_folder": str(draft_folder.Name),
                "entry_id": str(fwd.EntryID),
                "subject": str(fwd.Subject),
                "to": str(getattr(fwd, "To", "") or ""),
            }

        return self._run(_op)
