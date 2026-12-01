"""HTTP-level workflow for cross-station reset orders and actual reset replays."""

from .handoff import order_fingerprint, plan_order, reverse_reset, verify_bindings
from .store import BrokenEvidence, MissingRecord
from .values import InputError


def preview_order(store, workspace_id, payload):
    report, params, fingerprint = plan_order(store, workspace_id, payload)
    return {"report": report, "params": params, "fingerprint": fingerprint}


def save_order(store, workspace_id, payload):
    report, params, fingerprint = plan_order(store, workspace_id, payload)
    if order_fingerprint(params, report) != fingerprint:
        raise BrokenEvidence("The reset order fingerprint could not be reproduced.")
    order = store.create_reset_order(workspace_id, params, report, fingerprint)
    return order.public(), 201


def list_orders(store, workspace_id):
    return {"orders": [{"id": item["id"], "fingerprint": item["fingerprint"],
                        "created_at": item["created_at"],
                        "start": item["report"]["start_capture"]["name"],
                        "destination": item["report"]["destination_capture"]["name"],
                        "adopted_edges": item["report"]["recommendation"]["adopted_edges"],
                        "handed": item["report"]["recommendation"]["handed"],
                        "key_completed": item["report"]["recommendation"]["key_completed"],
                        "reset_count": len(item.get("reset_records", []))}
                       for item in store.list_reset_orders(workspace_id)]}


def read_order(store, workspace_id, order_id):
    order = store.find_reset_order(order_id, workspace_id)
    current = order_fingerprint(order.params, order.report)
    if current != order.fingerprint:
        raise BrokenEvidence("The stored reset order no longer matches its recorded fingerprint.")
    binding = verify_bindings(store, order)
    return order.public() | {"binding_check": binding, "fingerprint_ok": True}


def reset_point(store, workspace_id, order_id, payload):
    order = store.find_reset_order(order_id, workspace_id)
    if order_fingerprint(order.params, order.report) != order.fingerprint:
        raise BrokenEvidence("The reset order changed before this verification could run.")
    binding = verify_bindings(store, order)
    if not binding["holds"]:
        raise BrokenEvidence("A registration behind this order lost its original binding; the reset cannot run.")
    result = reverse_reset(store, order, payload)
    record_id = store.add_reset_record(order, result)
    return {"record_id": record_id, **result}, 201
