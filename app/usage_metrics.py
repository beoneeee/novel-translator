"""Local daily provider metrics. No request bodies, response text, keys or exception strings."""
import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import date, timedelta
from .config import DATA_DIR
from .providers.base import QuotaExhausted

TABLE="""CREATE TABLE IF NOT EXISTS calls(
 day TEXT, provider TEXT, model TEXT, task TEXT, requests INTEGER, failures INTEGER,
 quota INTEGER, cut INTEGER, tokens_in INTEGER, tokens_out INTEGER, cached INTEGER, elapsed REAL,
 PRIMARY KEY(day,provider,model,task))"""


def record(root,provider,model,task,elapsed,result,quota):
    root.mkdir(exist_ok=True,parents=True)
    data=(date.today().isoformat(),provider,model or '',task,1,int(result is None),int(quota),
          int(bool(getattr(result,'truncated',False))),getattr(result,'input_tokens',0) or 0,
          getattr(result,'output_tokens',0) or 0,getattr(result,'cached_tokens',0) or 0,elapsed)
    with closing(sqlite3.connect(root/'model-usage.sqlite',timeout=2)) as conn, conn:
        conn.execute(TABLE)
        conn.execute("""INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(day,provider,model,task) DO UPDATE SET
            requests=requests+1,failures=failures+excluded.failures,quota=quota+excluded.quota,
            cut=cut+excluded.cut,tokens_in=tokens_in+excluded.tokens_in,tokens_out=tokens_out+excluded.tokens_out,
            cached=cached+excluded.cached,elapsed=elapsed+excluded.elapsed""",data)


async def measured(provider,model,kw):
    result=None
    quota=False
    start=time.monotonic()
    try:
        result=await provider.complete(model=model,**kw)
        return result
    except QuotaExhausted:
        quota=True
        raise
    finally:
        try:
            await asyncio.to_thread(record,DATA_DIR,provider.id,model,kw.get('task','translate'),
                                    time.monotonic()-start,result,quota)
        except (AttributeError,OSError,sqlite3.Error,ValueError,TypeError):
            # Telemetry must never fail a provider call.
            pass


def report(root,days):
    today=date.today()
    start=(today-timedelta(days=days-1)).isoformat()
    data={'start':start,'today':today.isoformat(),'rows':[]}
    path=root/'model-usage.sqlite'
    if not path.exists():return data
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory=sqlite3.Row
        data['rows']=[dict(r) for r in conn.execute(
            'SELECT * FROM calls WHERE day>=? AND day<=? ORDER BY day DESC, requests DESC',
            (start,data['today']))]
    return data
