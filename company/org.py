"""Claude 当前组织、组织切换观测和各组织自己的额度快照。"""
import json
import os

from . import paths


def _blank():
    return {'uuid': None, 'name': '', 'type': '', 'switched_at': None, 'orgs': {}}


def current():
    try:
        doc = json.loads(paths.claude_config().read_text(encoding='utf-8'))
        account = doc.get('oauthAccount') or {}
        keys = ('organizationUuid', 'organizationName', 'organizationType')
        if any(key not in account for key in keys):
            return None
        uuid, name, kind = (account[key] for key in keys)
        if not isinstance(uuid, str) or not uuid.strip() or not isinstance(name, str) or not isinstance(kind, str):
            return None
        return {'uuid': uuid, 'name': name, 'type': kind}
    except Exception:
        return None


def cached():
    try:
        state = json.loads(paths.org_state_file().read_text(encoding='utf-8'))
        return state if isinstance(state, dict) else _blank()
    except Exception:
        return _blank()


def _number(value):
    return value if type(value) in (int, float) else None


def _pair(value):
    return list(value) if isinstance(value, (list, tuple)) and len(value) == 2 else [None, None]


def _write(state):
    path = paths.org_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('%s.%d.tmp' % (path.name, os.getpid()))
    try:
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
        os.replace(str(tmp), str(path))
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def observe(now, limits):
    state = cached()
    try:
        info = current()
        if info is None:
            return state
        out = dict(state)
        out.update(info)
        old_uuid = state.get('uuid')
        if not isinstance(old_uuid, str) or not old_uuid:
            out['switched_at'] = None
        elif old_uuid != info['uuid']:
            out['switched_at'] = now
        elif type(out.get('switched_at')) not in (int, float):
            out['switched_at'] = None
        orgs = state.get('orgs')
        orgs = dict(orgs) if isinstance(orgs, dict) else {}
        entry = orgs.get(info['uuid'])
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry.update({'name': info['name'], 'type': info['type']})
        entry.setdefault('five', [None, None])
        entry.setdefault('week', [None, None])
        entry.setdefault('seen_at', None)
        limits = limits if isinstance(limits, dict) else {}
        mtime = _number(limits.get('mtime'))
        age = _number(limits.get('age'))
        if mtime is None and age is not None and type(now) in (int, float):
            mtime = now - age
        switched_at = out.get('switched_at')
        if switched_at is None or (mtime is not None and mtime > switched_at):
            entry.update({'five': _pair(limits.get('five')), 'week': _pair(limits.get('week')), 'seen_at': now})
        orgs[info['uuid']] = entry
        out['orgs'] = orgs
        _write(out)
        return out
    except Exception:
        return locals().get('out', state)


def label(info, width):
    info = info if isinstance(info, dict) else {}
    name = info.get('name') if isinstance(info.get('name'), str) else ''
    kind = info.get('type')
    if '@' in name:
        text = '个人 Max' if kind == 'claude_max' else '个人 Pro' if kind == 'claude_pro' else '个人'
    else:
        text = name
    from . import render
    try:
        width = max(0, int(width))
    except (TypeError, ValueError, OverflowError):
        width = 0
    return render.clip(text, width)
