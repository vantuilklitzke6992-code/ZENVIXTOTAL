from collections import defaultdict
from threading import RLock


online_users = set()
socket_sids_by_user = defaultdict(set)
socket_user_by_sid = {}
socket_lifecycle_lock = RLock()


def register_socket(user_id, sid):
    with socket_lifecycle_lock:
        socket_user_by_sid[sid] = user_id
        socket_sids_by_user[user_id].add(sid)
        online_users.add(user_id)


def unregister_socket(sid):
    with socket_lifecycle_lock:
        user_id = socket_user_by_sid.pop(sid, None)
        if user_id is None:
            return None, 0
        user_sids = socket_sids_by_user.get(user_id, set())
        user_sids.discard(sid)
        remaining = len(user_sids)
        if not remaining:
            socket_sids_by_user.pop(user_id, None)
        return user_id, remaining


def socket_sids_for_user(user_id):
    with socket_lifecycle_lock:
        return tuple(socket_sids_by_user.get(user_id, ()))


def socket_connection_count(user_id):
    with socket_lifecycle_lock:
        return len(socket_sids_by_user.get(user_id, ()))
