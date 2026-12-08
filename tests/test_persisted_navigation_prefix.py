"""Bounded selection preserves the exact sorted-prefix persistence contract."""
import itertools
import json
import random

import pytest

import mdbm as m


def oracle(values,max_chars,budget):
    eligible=sorted(value for value in values if isinstance(value,str) and len(value)<=max_chars)[:4096]
    kept=[]
    for value in eligible:
        candidate=kept+[value]
        if len(json.dumps(candidate,ensure_ascii=True,separators=(',',':')).encode())>budget: break
        kept=candidate
    return kept


@pytest.mark.parametrize('budget',[2,3,6,16,35,64,127,256])
def test_all_orders_preserve_blocking_keys_and_json_escape_boundaries(monkeypatch,budget):
    monkeypatch.setattr(m,'PERSISTED_NAVIGATION_BYTES',budget)
    values=['','a'*10,'b'*12,'c'*6,'d','猫"\\']
    expected=oracle(values,256,budget)
    for order in itertools.permutations(values):
        assert m.Workspace._persisted_strings(iter(order),256)==expected


def test_removed_middle_key_still_blocks_a_later_shorter_key(monkeypatch):
    monkeypatch.setattr(m,'PERSISTED_NAVIGATION_BYTES',24)
    # The sorted prefix is only a. Removing b and c must not later admit d.
    values=['a'*10,'c'*6,'b'*12,'d']
    assert m.Workspace._persisted_strings(values,256)==['a'*10]
    assert m.Workspace._persisted_strings(values,256)==oracle(values,256,24)


@pytest.mark.parametrize('first',['a'*100,'a'+'猫'*80,'a'+'\\'*80])
def test_unfittable_first_key_blocks_every_later_key(monkeypatch,first):
    monkeypatch.setattr(m,'PERSISTED_NAVIGATION_BYTES',64)
    for order in itertools.permutations([first,'z','middle']):
        assert m.Workspace._persisted_strings(order,256)==[]


@pytest.mark.parametrize('budget',[16,64,256,16*1024,128*1024])
def test_duplicates_and_documented_count_cap_match_sorted_oracle(monkeypatch,budget):
    monkeypatch.setattr(m,'PERSISTED_NAVIGATION_BYTES',budget)
    for values in (['']*6000,['same']*5000,
                   ['z','a','a','b','b','c','c']*800):
        result=m.Workspace._persisted_strings(iter(values),256)
        assert result==oracle(values,256,budget)
        assert len(result)<=4096


def test_invalid_overlong_and_unicode_keys_match_independent_sorted_oracle(monkeypatch):
    rng=random.Random(2143)
    for budget in (2,35,127,1024,16*1024):
        monkeypatch.setattr(m,'PERSISTED_NAVIGATION_BYTES',budget)
        for case in range(20):
            values=[''.join(rng.choice('ab猫🐈"\\\n') for _ in range(rng.randrange(70)))
                    for _ in range(100)]
            values.extend([None,7,{},'overlong'*50,'a','a',''])
            expected=oracle(values,64,budget)
            rng.shuffle(values)
            assert m.Workspace._persisted_strings(iter(values),64)==expected


def test_long_candidate_sets_remain_small_before_json_serialization(monkeypatch):
    values=[f'heading-{i:06d}-'+'猫'*100 for i in range(20_000)]
    expected=oracle(values,256,m.PERSISTED_NAVIGATION_BYTES)
    original=m.bisect.insort; largest=0; encoded=[]; dumps=m.json.dumps
    def insert(selected,value):
        nonlocal largest
        result=original(selected,value); largest=max(largest,len(selected)); return result
    def encode(value,*args,**kwargs):
        if isinstance(value,str): encoded.append(value)
        return dumps(value,*args,**kwargs)
    monkeypatch.setattr(m.bisect,'insort',insert); monkeypatch.setattr(m.json,'dumps',encode)
    result=m.Workspace._persisted_strings(reversed(values),256)
    assert result==expected
    assert largest<150  # Size lower bound, including one transient candidate.
    assert encoded==values[:len(expected)+1]  # Only the exact prefix and first blocker.
