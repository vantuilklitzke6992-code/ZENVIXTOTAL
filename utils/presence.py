from collections import defaultdict


online_users = set()
socket_sids_by_user = defaultdict(set)
socket_user_by_sid = {}


def register_socket(user_id, sid):
    socket_user_by_sid[sid] = user_id
    socket_sids_by_user[user_id].add(sid)
    online_users.add(user_id)


def unregister_socket(sid):
    user_id = socket_user_by_sid.pop(sid, None)
    if user_id is None:
        return None, 0
    user_sids = socket_sids_by_user.get(user_id, set())
    user_sids.discard(sid)
    remaining = len(user_sids)
    if not remaining:
        socket_sids_by_user.pop(user_id, None)
    return user_id, remaining


def socket_connection_count(user_id):
    return len(socket_sids_by_user.get(user_id, ()))
