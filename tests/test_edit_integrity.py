"""Reference-model editing and rejected-edit/history transaction boundaries."""
import hashlib
import random

import pytest

import mdbm as m
from test_github_remote import make_workspace


def snapshot(doc):
    return (doc.text,doc.cursor,doc.anchor,doc.generation,tuple(doc._line_starts),
            tuple(doc.undo_stack),tuple(doc.redo_stack),doc.undo_bytes,doc.encoded_size)


@pytest.mark.parametrize('text,addition,newline,bom,maximum',[
    ('a','界界界','\n',False,8),
    ('a\nb','\n','\r\n',False,5),
    ('abc','x','\n',True,6),
])
def test_edit_cannot_exceed_actual_save_bytes(text,addition,newline,bom,maximum):
    doc=m.DocumentModel(text); doc.newline=newline; doc.bom=bom; doc.max_bytes=maximum
    doc.move_to(len(text)); before=snapshot(doc)
    with pytest.raises(m.MDBMError,match='UTF-8 size budget'): doc.insert(addition)
    assert snapshot(doc)==before


def test_workspace_encoded_budget_rejection_preserves_saveable_recoverable_text(tmp_path):
    w=make_workspace(tmp_path,persist=True)
    try:
        w.files.max_bytes=8; w.set_document(m.DocumentModel('a')); w.doc.move_to(1)
        w.handle_text('界界',paste=True)
        assert w.doc.text=='a界界' and w.doc.encoded_size==7
        w.handle_text('界',paste=True)
        assert w.doc.text=='a界界' and w.notice_error and 'UTF-8 size budget' in w.notice
        w.persist_recovery()
        record=w.store.read_recovery(w.store.recovery_name,8)
        assert record['documents'][0]['text']=='a界界'
        w.perform_save(tmp_path/'valid.md',None)
        assert (tmp_path/'valid.md').read_bytes()=='a界界'.encode() and not w.doc.dirty
    finally: w.store.close()


def test_shrinking_preexisting_overbudget_document_remains_possible():
    doc=m.DocumentModel('界'*10); doc.max_bytes=9; doc.max_chars=9
    doc.replace_range(0,1,'')
    assert doc.text=='界'*9 and doc.encoded_size==27
    doc.replace_range(0,6,'')
    assert doc.text=='界'*3 and doc.encoded_size==9
    with pytest.raises(m.MDBMError): doc.insert('a')


def test_inactive_recovered_replacement_keeps_workspace_byte_limit(tmp_path):
    w=make_workspace(tmp_path); w.files.max_bytes=8
    w.set_document(m.DocumentModel('one')); first=w._active_state()
    w.new_document(); second=w._active_state()
    records=[]
    for state,text in ((first,'界界'),(second,'other')):
        records.append({'document_id':state.id,'path':None,'text':text,
                        'digest':hashlib.sha256(text.encode()).hexdigest(),
                        'baseline':state.doc.digest,'fingerprint':None})
    w.restore_recovery_bundle({'schema':'mdbm-recovery/2.0','root':str(w.files.root),
                               'documents':records,'active_document':second.id})
    assert w._active_state() is second and first.doc.text=='界界'
    assert first.doc.max_bytes==first.doc.max_chars==8
    with pytest.raises(m.MDBMError,match='UTF-8 size budget'): first.doc.insert('界')


@pytest.mark.parametrize('needle,value,text,newline,bom,maximum',[
    ('a','a'*10000,'a'*10000,'\n',False,10000),
    ('a','界','aa','\n',False,4),
    ('x','\n','xxx','\r\n',False,4),
    ('x','yy','xxx','\n',True,8),
])
def test_replace_all_checks_budget_before_allocating_result(needle,value,text,newline,bom,maximum):
    class NoReplace(str):
        def replace(self,*args,**kwargs):
            pytest.fail('Oversized replacement allocated before its budget check')
    doc=m.DocumentModel(NoReplace(text)); doc.newline=newline; doc.bom=bom
    doc.max_chars=maximum; doc.max_bytes=maximum
    before=snapshot(doc)
    with pytest.raises(m.MDBMError,match='size budget'): doc.replace_all(needle,value)
    assert snapshot(doc)==before


@pytest.mark.parametrize('text,needle,value,newline,bom',[
    ('aaaaa','aa','界','\n',False),
    ('one\none\n','one','two\nthree','\r\n',True),
    ('界界界','界','a','\r',False),
    ('abc','absent','d','\n',False),
    ('hello','l','l','\n',False),
])
def test_replace_all_is_one_literal_undo_step(text,needle,value,newline,bom):
    doc=m.DocumentModel(text); doc.newline=newline; doc.bom=bom
    doc.move_to(len(text),True); before=(doc.text,doc.cursor,doc.anchor)
    expected=text.replace(needle,value)
    assert doc.replace_all(needle,value)==text.count(needle)
    assert doc.text==expected
    assert doc.encoded_size==len(expected.replace('\n',newline).encode())+(3 if bom else 0)
    changed=text!=expected
    assert len(doc.undo_stack)==int(changed)
    if changed:
        assert doc.undo() and (doc.text,doc.cursor,doc.anchor)==before
        assert doc.redo() and doc.text==expected


def test_replace_all_rejects_empty_needle_and_readonly_source():
    doc=m.DocumentModel('source')
    with pytest.raises(m.MDBMError,match='empty'): doc.replace_all('','x')
    doc.readonly=True
    with pytest.raises(m.MDBMError,match='read-only'): doc.replace_all('source','new')
    assert doc.text=='source' and doc.generation==0


def test_replace_cursor_and_anchor_are_stable_through_undo_redo():
    doc=m.DocumentModel(); doc.replace_range(0,0,'text',cursor=100,anchor=-2)
    expected=(doc.text,doc.cursor,doc.anchor)
    assert expected==('text',4,0)
    assert doc.undo() and doc.redo()
    assert (doc.text,doc.cursor,doc.anchor)==expected


@pytest.mark.parametrize('operation',['undo','redo'])
def test_history_is_not_consumed_when_operation_is_rejected(operation):
    doc=m.DocumentModel('original')
    if operation=='undo': doc.replace_range(0,len(doc.text),'x')
    else:
        doc.replace_range(0,len(doc.text),'larger result'); doc.undo()
    doc.max_bytes=1; doc.max_chars=1
    before=snapshot(doc)
    with pytest.raises(m.MDBMError): getattr(doc,operation)()
    assert snapshot(doc)==before
    doc.max_bytes=100; doc.max_chars=100
    assert getattr(doc,operation)()


def test_seeded_history_sequences_match_independent_snapshot_model():
    rng=random.Random(230812)
    doc=m.DocumentModel('alpha\n界e\u0301\n')
    reference=(doc.text,doc.cursor,doc.anchor); undo=[]; redo=[]
    for _ in range(2000):
        action=rng.choice(('edit','edit','move','undo','redo','format'))
        text,cursor,anchor=reference
        if action=='edit':
            a,b=sorted((rng.randrange(len(text)+1),rng.randrange(len(text)+1)))
            value=''.join(rng.choice('ab\n界é\u0301') for _ in range(rng.randrange(5)))
            length=len(text)-(b-a)+len(value)
            after=rng.randrange(-3,length+4); new_anchor=rng.choice([None,after,-2,length+3])
            changed=(text[:a]+value+text[b:],max(0,min(length,after)),
                     None if new_anchor is None else max(0,min(length,new_anchor)))
            doc.replace_range(a,b,value,cursor=after,anchor=new_anchor)
            if text[a:b]!=value:
                undo.append((reference,changed)); redo.clear()
            reference=changed
        elif action=='move':
            position=rng.randrange(len(text)+1); selecting=rng.choice((False,True))
            # The reference uses complete grapheme spans, independently of the
            # editor's line-local implementation and its navigation fast path.
            for match in m.GRAPHEMES.finditer(text):
                if match.start()<position<match.end(): position=match.start(); break
            doc.move_to(position,selecting)
            reference=(text,position,(cursor if anchor is None else anchor) if selecting else None)
        elif action=='undo':
            assert doc.undo()==bool(undo)
            if undo:
                entry=undo.pop(); redo.append(entry); reference=entry[0]
        elif action=='redo':
            assert doc.redo()==bool(redo)
            if redo:
                entry=redo.pop(); undo.append(entry); reference=entry[1]
        else:
            doc.newline=rng.choice(('\n','\r\n','\r')); doc.bom=rng.choice((False,True))
        assert (doc.text,doc.cursor,doc.anchor)==reference
        assert 0<=doc.cursor<=len(doc.text)
        assert doc.anchor is None or 0<=doc.anchor<=len(doc.text)
        assert list(doc._line_starts)==[0]+[i+1 for i,ch in enumerate(doc.text) if ch=='\n']
        expected=len(doc.text.replace('\n',doc.newline).encode('utf-8'))+(3 if doc.bom else 0)
        assert doc.encoded_size==expected
        assert doc.undo_bytes==sum(delta.size for delta in doc.undo_stack)
