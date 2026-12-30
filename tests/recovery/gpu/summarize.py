"""Check native presentation before external redraw, touch, ownership, repeatability and package identity."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from probe import HERE, APP, REVOKE, digest, matrix, name

EDGE = [[1, 747, 855], [0, 747, 855]]
OLD = '847d01125bc4f402a2ed29bb73fa888e54c96446d1d37f316d88ebbf7f7b789c'


def stages(j):
    return {i['stage']: i for i in j['samples']}


def ready(r):
    return (r['layout'] == 4 and r['source'] == [748, 856] and r['height'] == 856 and
            r['stream'] and r['live'] == 2 and not r['pending'] and not r['locked'])


def evaluate(j, item):
    mode, pos, kind, delay = item
    assert (j['mode'], j['pos'], j['kind'], j['delay']) == item, 'incorrect scenario metadata'
    assert j['drained'] and j['headers'] and j['decoders'], 'OMX resources'
    assert j['viewport'] == [10, 112, 748, 856], 'native viewport'
    assert all(x[3] == j['viewport'] for x in j['commands']), 'non-native rendering'
    t = stages(j)
    a, b, v = t['start'], t.get('returned', t['long_wait']), t['more_video']
    # videoLocked == 2 identifies the explicit wait state only during an unreturned read.
    assert 'reattach' not in t and not any(r['locked'] == 1 for r in j['samples']), 'video disabled'
    assert all(r['locked'] == (2 if 'finish' in kind and delay == 9000 and r['stage'] == 'long_wait' else 0)
               for r in j['samples']), 'unexpected GPU wait state'
    assert v['imports'] == v['drops'], 'outstanding image'
    assert not any(d['GPU_lease'] for d in j['dispatches']), 'input during delayed GPU read'
    assert all(d['draws'] > a['draws'] for d in j['dispatches']), 'input on old picture'
    assert v['requests'] == a['requests'] and v['video_starts'] == a['video_starts'], 'unsolicited re-entry'
    if mode in ('direct_rgba', 'direct_bgra'):
        assert v['imports'] > 0 and not v['uploads'] and not v['copies'], 'lost direct import'
    elif mode == 'show':
        assert not v['imports'] and v['uploads'] > 0, 'ordinary upload path'
    if 'finish' in kind:
        assert len(j['leases']) == 1 and t['early']['pending'], 'GPU delay did not occur'
        start, end, addr, drop = j['leases'][0]
        assert addr and end-start == delay and drop >= end, 'early GPU retirement'
        assert all(d['ms'] >= drop for d in j['dispatches']), 'input before release'
        if delay == 9000:
            assert t['long_wait']['pending'] and not t['long_wait']['touches'], 'unconfirmed GPU read'
    else:
        assert not j['leases'], 'unexpected delayed read'
    if kind == 'qt':
        assert len(j['skipped']) == delay, 'requested dropped callback count'
    if kind in ('flow', 'egl', 'last'):
        assert j['misses'] and j['first_egl'], 'missing fault'
        assert j['commands'] and j['commands'][0][0] >= j['first_egl'][0] + delay - .02, 'draw during EGL gap'
        assert not t['early']['height'], 'stale publication during EGL gap'
        if kind == 'flow' and delay >= 3300:
            assert not t['touch']['touches'], 'click queued during EGL loss'
    if kind in ('qt_block', 'qt_flow', 'qt_last') or (kind == 'qt' and delay == 10):
        assert j['skipped'] and not t['early_touch']['touches'], 'touch while Qt callback missing'
    if kind == 'qt_block':
        assert not j['dispatches'] and not t['touch']['touches'], 'input under callback blackout'
        assert not b['height'] and b['live'] == -5 and b['draws'] == a['draws'], 'no quiet waiting after starvation'
        assert b['decoded'] == a['decoded']+1 == b['sent'], 'expected one frame'
        assert ready(v) and v['draws'] > a['draws'], 'callback restoration'
        return '等待后恢复'
    if kind in ('qt_flow', 'qt_last'):
        assert j['commands'] and j['commands'][0][0] >= a['time'] + delay - .02, 'draw during Qt loss'
        if kind == 'qt_flow':
            assert not t['touch']['touches'], 'Qt delayed stream tap'
    revoked = kind.rsplit('_', 1)[-1] in REVOKE
    if revoked:
        if kind.startswith('qt_'):
            assert j['skipped'], 'missing suppressed Qt update'
        else:
            assert t['revoking']['pending'], 'native reader already returned before revocation'
        assert not j['dispatches'] and not t['touch']['touches'], 'input after revocation'
        assert v['draws'] == t['early']['draws'], 'redraw after revocation'
        assert not any(t[x]['height'] for x in ('settled', 'touch', 'long_wait', 'external_redraw', 'more_video')), 'revoked frame shown'
        return '让屏'
    # b and the tested click always precede both an explicit callback and resumption of packets.
    assert ready(b) and b['draws'] > a['draws'], 'no autonomous recovery'
    assert ready(v), 'resumed stream'
    assert t.get('late_touch', t['touch'])['touches'] == EDGE, 'native corner click'
    if kind not in ('flow', 'qt_flow', 'stream_finish'):
        if kind in ('last', 'qt_last'):
            assert b['decoded'] - a['decoded'] > 1 and b['decoded'] == t['early']['decoded'], 'flow-to-still'
        else:
            assert b['decoded'] - a['decoded'] == b['sent'] - a['sent'] == 1, 'not exactly one frame'
        expected = 2 if kind == 'finish' and delay >= 750 else 1
        assert b['draws'] - a['draws'] == expected, 'unexpected repeated/missing submissions'
        if expected == 2:
            assert j['commands'][1][0] >= j['leases'][0][3] and not j['commands'][1][2], 'unsafe fallback'
            assert b['uploads'] > a['uploads'], 'no upload after delayed read'
        return '自动恢复'
    assert b['decoded'] > a['decoded'] + 10 and v['draws'] > b['draws'], 'continuous playback'
    return '自动恢复'


def main():
    if not __debug__:
        raise SystemExit('Assertions required')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('paths', nargs='*', type=Path, help='use one folder for development checks')
    p.add_argument('--pkg', type=Path, default=APP / 'build/pkg')
    args = p.parse_args()
    roots = [HERE / folder for folder in (args.paths or ['results1', 'results2'])]
    review, guards = matrix()
    items = review + guards
    expected = {name(item) + '.json' for item in items} | {'summary.json'}
    hashes = []
    for root in roots:
        files = {p.name: digest(p) for p in sorted(root.glob('*.json'))}
        assert set(files) == expected, (root, set(files) ^ expected)
        hashes.append(files)
    assert all(record == hashes[0] for record in hashes), 'rounds differ'
    exe = digest(args.pkg / 'Lysview.exe')
    rows, errors, state, previous = [], [], Counter(), Counter()
    for i, item in enumerate(items):
        key = name(item)
        j = json.loads((roots[0] / (key + '.json')).read_text())
        assert j['exe'] == exe, key
        try:
            outcome = evaluate(j, item)
        except AssertionError as e:
            errors.append((key, str(e)))
            print('FAILED', key, e)
            continue
        state[outcome] += 1
        s = stages(j)
        a, b = s['start'], s.get('returned', s['long_wait'])
        before = ''
        old = HERE / 'base17' / (key + '.json')
        if old.exists():
            j0 = json.loads(old.read_text())
            assert j0['exe'] == OLD
            try:
                before = evaluate(j0, item)
            except AssertionError as e:
                before = str(e)
            previous[before] += 1
        rows.append([key, '复审' if i < len(review) else '新增', *item, before, outcome, b['decoded']-a['decoded'],
                     b['draws']-a['draws'], b['height'], b['live'], len(j['dispatches']), b['imports'],
                     b['uploads'], b['copies'], j['headers'], j['decoders']])
    assert not errors, f'{len(errors)}/{len(items)} failures'
    assert state == {'自动恢复': 151, '让屏': 21, '等待后恢复': 3}
    print('PASS', len(items), 'cases', len(roots), 'rounds', dict(state), exe)
    print('0.2.17', dict(previous))
    if len(roots) == 2:
        (HERE / 'matched.sha256').write_text(''.join(f'{h}  {f}\n' for f, h in hashes[0].items()))
        with (HERE / 'summary.csv').open('w', encoding='utf-8-sig') as out:
            writer = csv.writer(out)
            writer.writerow(['编号', '归属', '渲染', '阶段', '时序', '毫秒或跳过回调轮数', '0.2.17首个不符项或结果', '0.2.19结果',
                             '新增解码', '新增绘制命令', '恢复后高度', '状态', '手势请求', '导入', '上传', '行拷贝', '回收缓冲', '回收解码器'])
            writer.writerows(rows)


if __name__ == '__main__':
    main()
