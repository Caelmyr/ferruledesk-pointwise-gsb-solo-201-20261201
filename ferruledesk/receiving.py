"""Immutable local receiving entries, bound to evidence that can be replayed."""

from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from .archive import create_exchange
from .store import BrokenEvidence, MissingRecord, StaleRecord, hash_data, json_text
from .values import InputError, integer, member, now_iso, record_id, text_value


DISPOSITIONS = ("suitable for review", "hold for reinspection", "returned to supplier")
RECEIPT_SCHEMA = "ferruledesk-receiving-v1"


@dataclass(frozen=True)
class ReceivingAction:
    record_id: str
    workspace: str
    revision: int
    evidence_id: str
    evidence_hash: str
    optical_subject: str
    batch_position: str
    disposition: str
    inspector: str
    note: str
    signed_at: str
    review_revision: int
    previous: str | None

    @classmethod
    def from_row(cls, row):
        return cls(row["id"], row["workspace_id"], row["revision"], row["result_id"],
                   row["result_fingerprint"], row["subject"], row["batch_position"],
                   row["disposition"], row["inspector"], row["note"], row["created_at"],
                   row["review_revision"], row["previous_id"])

    def public(self):
        return {
            "id": self.record_id,
            "workspace_id": self.workspace,
            "revision": self.revision,
            "result_id": self.evidence_id,
            "result_fingerprint": self.evidence_hash,
            "subject": self.optical_subject,
            "batch_position": self.batch_position,
            "disposition": self.disposition,
            "inspector": self.inspector,
            "note": self.note,
            "created_at": self.signed_at,
            "review_revision": self.review_revision,
            "previous_id": self.previous,
        }


def _rows(store, workspace):
    store.find_workspace(workspace)
    with closing(store.connect()) as connection:
        entries = connection.execute(
            "SELECT * FROM receiving WHERE workspace_id=? ORDER BY revision DESC", (workspace,)
        ).fetchall()
    return [ReceivingAction.from_row(row) for row in entries]


def _target(payload):
    subject = text_value(payload.get("subject"), "Optical component identifier", 84)
    position = text_value(payload.get("batch_position", ""), "Tray or batch position", 64, required=False)
    return subject, position


def _input(payload):
    revision = integer(payload.get("revision", 0), "Receiving revision", 0, 2000)
    evidence = record_id(payload.get("result_id"), "receiving evidence")
    inspector = text_value(payload.get("inspector"), "Receiving inspector", 50)
    note = text_value(payload.get("note", ""), "Receiving note", 700, required=False)
    disposition = member(payload.get("disposition"), DISPOSITIONS, "Receiving disposition")
    return revision, evidence, disposition, inspector, note


def _latest_review(connection, evidence):
    return connection.execute(
        "SELECT revision, status FROM review WHERE result_id=? ORDER BY revision DESC LIMIT 1", (evidence,)
    ).fetchone()


def _target_review(connection, workspace, subject, position):
    return connection.execute(
        "SELECT * FROM receiving WHERE workspace_id=? AND subject=? AND batch_position=? "
        "ORDER BY revision DESC LIMIT 1", (workspace, subject, position)
    ).fetchone()


def _same_action(previous, evidence, disposition, inspector, note):
    return (
        previous["result_id"] == evidence
        and previous["disposition"] == disposition
        and previous["inspector"] == inspector
        and previous["note"] == note
    )


def save_receipt(store, workspace, payload):
    subject, position = _target(payload)
    expected, evidence_id, disposition, inspector, note = _input(payload)
    evidence = store.find_result(evidence_id)
    if evidence.workspace_id != workspace or evidence.operation != "receipt":
        raise InputError("Choose a receiving evidence check from this survey.")
    store.verify_result_sources(evidence)
    if disposition != "suitable for review" and not note:
        raise InputError("Record the reason for holding or returning a component.")
    with store.transaction() as connection:
        current = connection.execute(
            "SELECT * FROM receiving WHERE workspace_id=? ORDER BY revision DESC LIMIT 1", (workspace,)
        ).fetchone()
        previous = _target_review(connection, workspace, subject, position)
        actual = current["revision"] if current is not None else 0
        if expected != actual:
            if previous is not None and previous["revision"] == expected + 1 and _same_action(previous, evidence_id, disposition, inspector, note):
                return ReceivingAction.from_row(previous)
            raise StaleRecord("Receiving changed in another window. Reload the current log before signing.")
        if actual >= 200:
            raise InputError("The survey has reached the receiving log limit. Start a separate survey.")
        review = _latest_review(connection, evidence_id)
        if disposition == "suitable for review":
            if review is None or review["status"] != "verified":
                raise InputError("A verified optical finding is required for this receiving entry.")
            if not evidence.report.get("decision", {}).get("usable"):
                raise InputError("This evidence does not provide the required support in every zone.")
        key, recorded = uuid4().hex, now_iso()
        previous_id = previous["id"] if previous is not None else None
        review_revision = review["revision"] if review is not None else 0
        next_revision = actual + 1
        connection.execute(
            "INSERT INTO receiving VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, workspace, next_revision, evidence_id, evidence.fingerprint, subject, position,
             disposition, inspector, note, recorded, review_revision, previous_id),
        )
    return ReceivingAction(key, workspace, next_revision, evidence_id, evidence.fingerprint,
                           subject, position, disposition, inspector, note, recorded, review_revision, previous_id)


def receipt_list(store, workspace):
    entries = _rows(store, workspace)
    subjects = set()
    latest = []
    for row in entries:
        key = (row.optical_subject, row.batch_position)
        if key not in subjects:
            subjects.add(key)
            latest.append(row.public())
    counters = {name: sum(row["disposition"] == name for row in latest) for name in DISPOSITIONS}
    return {
        "revision": entries[0].revision if entries else 0,
        "current": latest,
        "history": [entry.public() for entry in entries],
        "counts": counters,
    }


def _frozen_receipt(store, workspace, identity):
    identity = record_id(identity, "receiving entry")
    store.find_workspace(workspace)
    with closing(store.connect()) as connection:
        row = connection.execute("SELECT * FROM receiving WHERE id=? AND workspace_id=?", (identity, workspace)).fetchone()
        if row is None:
            raise MissingRecord("This receiving entry does not exist in the active survey.")
        receipt = ReceivingAction.from_row(row)
        reviews = connection.execute(
            "SELECT status, revision, reviewer, recorded_at FROM review WHERE result_id=? ORDER BY revision",
            (receipt.evidence_id,),
        ).fetchall()
    result = store.find_result(receipt.evidence_id)
    if result.fingerprint != receipt.evidence_hash or result.workspace_id != workspace:
        raise BrokenEvidence("The saved optical receipt lost its original binding.")
    return receipt, result, [dict(entry) for entry in reviews]


def receipt_details(store, workspace, identity):
    receipt, result, review_history = _frozen_receipt(store, workspace, identity)
    applied = next((row for row in review_history if row["revision"] == receipt.review_revision), None)
    if receipt.review_revision and applied is None:
        raise BrokenEvidence("The frozen review revision is absent from the saved evidence.")
    current = review_history[-1] if review_history else None
    return {
        "receipt": receipt.public(),
        "finding": {"title": result.report["title"], "decision": result.report["decision"],
                    "statistics": result.report["statistics"], "source_checks": result.source},
        "review_at_signing": applied,
        "current_review": current,
        "review_changed": current != applied,
    }


def export_receipt(store, workspace, identity):
    receipt, result, _ = _frozen_receipt(store, workspace, identity)
    report = receipt_details(store, workspace, identity)
    source = create_exchange(store, store.find_workspace(workspace), [result.id], True)
    payload = json_text({"schema": RECEIPT_SCHEMA, **report,
                         "source_archive_sha256": hash_data(source)}).encode("utf-8")
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("receiving.json", payload)
        archive.writestr("source-evidence.zip", source)
    return output.getvalue()
