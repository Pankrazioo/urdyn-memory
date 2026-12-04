"""Bounded validation and incremental JSON for document snapshots only."""
import dataclasses
from datetime import datetime
import json
import math
import types
import typing

MAX_SNAPSHOT_DEPTH = 32

def validate_snapshot(value, schema):
    from ._documents import DocumentError
    def invalid():raise DocumentError('invalid_snapshot','Snapshot structure/type invalid or depth exceeds 32')
    # Iterative preflight before recursive schema processing/asdict/JSON output.
    pending=[(value,0)]
    while pending:
        node,depth=pending.pop()
        if depth>MAX_SNAPSHOT_DEPTH:invalid()
        if type(node) is dict:
            if any(type(k) is not str for k in node):invalid()
            pending.extend((v,depth+1) for v in node.values())
        elif type(node) is list:pending.extend((v,depth+1) for v in node)
        elif type(node) not in (str,int,float,bool,type(None)):invalid()
    def matches(v,t):
        origin=typing.get_origin(t);args=typing.get_args(t)
        if origin in (typing.Union,types.UnionType):return any(matches(v,a) for a in args)
        if dataclasses.is_dataclass(t):
            if type(v) is not dict:return False
            fields={f.name:f for f in dataclasses.fields(t)};hints=typing.get_type_hints(t)
            if set(v)-set(fields):return False
            return all((name in v and matches(v[name],hints[name])) or
                       (name not in v and (f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING))
                       for name,f in fields.items())
        if origin in (tuple,list):
            if type(v) is not list:return False
            if origin is list or (len(args)==2 and args[1] is Ellipsis):return all(matches(x,args[0]) for x in v)
            return len(v)==len(args) and all(matches(x,a) for x,a in zip(v,args))
        if t is datetime:
            if type(v) is not str:return False
            try:datetime.fromisoformat(v)
            except ValueError:return False
            return True
        if t is float:
            if type(v) not in (float,int):return False
            try:return math.isfinite(v)
            except OverflowError:return False
        return type(v) is t
    if not matches(value,schema):invalid()

def iter_json(value):
    """No asdict/full-string copy. String fragments are bounded before escaping."""
    if isinstance(value,datetime):value=value.isoformat()
    if dataclasses.is_dataclass(value):
        yield '{'
        for i,f in enumerate(dataclasses.fields(value)):
            if i:yield ','
            yield json.dumps(f.name);yield ':'
            yield from iter_json(getattr(value,f.name))
        yield '}'
    elif isinstance(value,dict):
        yield '{'
        for i,(k,v) in enumerate(value.items()):
            if i:yield ','
            yield json.dumps(k);yield ':';yield from iter_json(v)
        yield '}'
    elif isinstance(value,(tuple,list)):
        yield '['
        for i,v in enumerate(value):
            if i:yield ','
            yield from iter_json(v)
        yield ']'
    elif isinstance(value,str):
        yield '"'
        for start in range(0,len(value),4096):yield json.dumps(value[start:start+4096],ensure_ascii=True)[1:-1]
        yield '"'
    else:yield json.dumps(value,allow_nan=False)
