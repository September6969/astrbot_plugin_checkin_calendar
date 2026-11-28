"""机器人月排行的图文表现。"""
import hashlib

from .presentation import clean_name, font_faces, shared_css, theme_class


def ranking_payload(snapshot):
    year, month = map(int, snapshot.month.split('-'))
    rows = [{
        'rank': i + 1,
        'name': clean_name(e.name) if e.name else '用户·' + hashlib.sha256(e.actor.encode('utf-8')).hexdigest()[:8],
        'total': e.total, 'days': e.days,
        'color': ['#be252a','#c63832','#d54d39','#df6543','#e67c4c','#ed9558','#efac67','#f3bd74','#f6ce83','#f6da92'][i],
    } for i, e in enumerate(snapshot.entries)]
    top = max((r['total'] for r in rows), default=0)
    for r in rows:
        r['pct'] = round(r['total'] / top * 100, 1) if top > 0 else 0
    title = f'{year}年{month}月 🦌馆排行榜'
    text = title + '总次数参与人数次天暂无记录机器人全部用户仅展示前十名按次数活跃天数排序匿名昵称暂未获取' + ''.join(r['name'] for r in rows)
    return {'title':title, 'month':snapshot.month, 'total':snapshot.total, 'participants':snapshot.participants,
            'rows':rows, 'fonts':font_faces(text), 'unknown_names':any(not e.name for e in snapshot.entries),
            'base_css':shared_css(), 'theme_class':theme_class()}


def ranking_text(data):
    rows = [f"{r['rank']}. {r['name']}：{r['total']} 次 · {r['days']} 天" for r in data['rows']]
    return '\n'.join([data['title'], f"总次数 {data['total']} 次 · 参与人数 {data['participants']} 人", *rows,
                      '机器人全部用户 · 仅展示前十名' if rows else '本月暂无记录',
                      '按次数、活跃天数排序；同分按稳定用户标识排列。'])
