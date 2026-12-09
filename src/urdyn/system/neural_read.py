"""Request-local current-record projection under the canonical lifecycle lock.

No handle or permission cache. Reentrant canonical writes invalidate the view;
cooperating external writers wait for the bounded navigation request to finish.
The event order of current memories is kept per Brain across requests and
brought up to date from the events after its cursor (see `_EventOrder`).
"""
from contextvars import ContextVar
from functools import wraps
import os
import threading
from urdyn._lifecycle import lifecycle

_active=ContextVar('urdyn_neural_read',default=None)


def _stamp(handle):
    return tuple((s.st_dev,s.st_ino) for s in ((handle.path/'.urdyn').stat(),(handle.path/'.urdyn/memory.db').stat()))


class _EventOrder:
    """Event sequence of every current memory of one Brain, read once.

    Events are append-only, so only the suffix after the cursor is read. It
    starts again when the storage files were replaced or the event at the
    cursor is no longer the one it read (a restore). Callers hold the Brain's
    lifecycle lock, which serializes every use of one instance.
    """
    PAGE=256

    def __init__(self):
        self.stamp=None;self.cursor=0;self.anchor=None;self.order={}

    def refresh(self,handle):
        stamp=_stamp(handle)
        if stamp!=self.stamp or not self._anchor_holds(handle):
            self.stamp=stamp;self.cursor=0;self.anchor=None;self.order={}
        while True:
            page=handle.memory_refs(after=self.cursor,limit=self.PAGE)
            for seq,mid,_,_,_,supersedes,old in page:
                if supersedes:self.order.pop(supersedes,None)
                if not old:self.order[mid]=seq
            if page:self.cursor,self.anchor=page[-1][0],page[-1][1]
            if len(page)<self.PAGE:return

    def _anchor_holds(self,handle):
        if self.anchor is None:return self.cursor==0
        rows=handle.memory_refs(after=self.cursor-1,limit=1)
        return bool(rows) and (rows[0][0],rows[0][1])==(self.cursor,self.anchor)


_orders={};_orders_guard=threading.Lock()


def _event_order(handle):
    with _orders_guard:
        return _orders.setdefault((str(handle.path),handle.urdyn_id),_EventOrder())


class ReadScope:
    def __init__(self,neural,principal,brain):
        self.board,self.operational=neural.board,neural.operational
        self.principal,self.brain=principal,brain
        self.cursor=0;self.order={};self.current={};self.initialized=False
        self.process_thread=(os.getpid(),threading.get_ident());self.storage=None

    def matches(self,neural,principal,brain):
        return (self.process_thread==(os.getpid(),threading.get_ident()) and self.board is neural.board and self.operational is neural.operational
                and (self.principal,self.brain)==(principal,brain))

    def refresh(self,handle):
        # A same-thread restore can replace storage while retaining Brain ID and
        # event cursor. Never carry a snapshot across that replacement.
        stamp=_stamp(handle)
        if self.storage is not None and stamp!=self.storage:raise ValueError('Brain storage changed during navigation')
        self.storage=stamp
        if self.initialized and not handle.memory_refs(after=self.cursor,limit=1):return
        self.current.clear()
        shared=_event_order(handle);shared.refresh(handle)
        self.cursor,self.order=shared.cursor,shared.order
        self.initialized=True

    def records(self,api,handle,binding):
        self.refresh(handle);key=(handle.urdyn_id,binding)
        if key not in self.current:
            rows=api._current(handle,binding);by_record={}
            if handle.memory_refs(after=self.cursor,limit=1):raise ValueError('canonical state changed while reading')
            for _,record in rows:by_record.setdefault(record.get('record_id'),record)
            self.current[key]=by_record
        return self.current[key]


def current_scope(neural,principal,brain):
    scope=_active.get()
    return scope if scope is not None and scope.matches(neural,principal,brain) else None


def read_scope(method):
    @wraps(method)
    def call(neural,principal,brain,*args,**kwargs):
        if neural.operational is None:return method(neural,principal,brain,*args,**kwargs)
        if current_scope(neural,principal,brain) is not None:return method(neural,principal,brain,*args,**kwargs)
        handle=neural.board._open(principal,brain,'read')
        with lifecycle(handle.path):
            token=_active.set(ReadScope(neural,principal,brain))
            try:return method(neural,principal,brain,*args,**kwargs)
            finally:_active.reset(token)
    return call
