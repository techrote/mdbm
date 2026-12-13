"""Double-click and word-drag select complete runs without scanning prior words."""
import random

import pytest
import regex

import mdbm as m


@pytest.mark.parametrize('text,position,selected',[
    ('one two',1,'one'),('one two',3,' '),('one two',7,'two'),
    ('one---two',4,'---'),('x\t\t y',2,'\t\t '),
    ('A界e\u0301 B',3,'A界e\u0301'),('word 😀!! next',6,'😀!!'),
    ('word 👩\u200d💻!! next',5,'👩\u200d💻'),('word 👩\u200d💻!! next',6,'👩\u200d💻'),
    ('word 👩\u200d💻!! next',7,'👩\u200d💻!!'),('\u0600A next',0,'\u0600A'),
    ('\u0600A next',1,'\u0600A'),('🇬🇧 next',1,'🇬🇧'),
    ('before\n\nafter',7,''),('before\n\nafter',6,'before'),
    ('before\n\nafter',13,'after'),('',0,''),
])
def test_pointed_word_punctuation_or_whitespace_is_complete(text,position,selected):
    doc=m.DocumentModel(text); doc.goal_column=80
    doc.select_word(position)
    assert doc.selected_text()==selected and doc.goal_column is None


def test_all_positions_match_line_partition_rounded_outward_to_graphemes():
    rng=random.Random(92)
    for _ in range(400):
        text=''.join(rng.choice('ab 界e\u0301\t\n._👩\u200d💻\u202e\x1b')
                     for _ in range(rng.randrange(1,120)))
        doc=m.DocumentModel(text)
        for position in range(len(text)+1):
            row=doc.row_of(position); start=doc.line_start(row); line=doc.line(row)
            offset=position-start
            if offset==len(line) and offset: offset-=1
            expected=(position,position)
            for match in regex.finditer(r'\w+|[^\w\s]+|\s+',line):
                if match.start()<=offset<match.end():
                    boundaries=[0]+[cluster.end() for cluster in regex.finditer(r'\X',line)]
                    expected=(start+max(boundary for boundary in boundaries if boundary<=match.start()),
                              start+min(boundary for boundary in boundaries if boundary>=match.end()))
                    break
            doc.select_word(position)
            assert (doc.anchor,doc.cursor)==expected


def test_far_right_word_selection_does_not_enumerate_the_hidden_prefix(monkeypatch):
    doc=m.DocumentModel('word '*100_000+'last')
    monkeypatch.setattr(m.regex,'finditer',lambda *args,**kwargs:pytest.fail('Enumerated earlier words'))
    doc.select_word(499_997)
    assert doc.selection==(499_995,499_999)
    doc.select_word(499_999)
    assert doc.selection==(499_999,500_000)
    doc.select_word(len(doc.text))
    assert doc.selection==(500_000,500_004)


def test_word_selection_does_not_copy_the_whole_line(monkeypatch):
    doc=m.DocumentModel('line\n'+'word '*100_000+'last\nnext')
    monkeypatch.setattr(doc,'line',lambda row:pytest.fail('Copied the hidden source line'))
    doc.select_word(500_006)
    assert doc.selection==(500_005,500_009)


@pytest.mark.parametrize('text,start,expected',[
    ('A 👩\u200d💻 Z',2,5),('\u0600A next',0,2),
    ('x 👨\u200d👩\u200d👧 tail',2,7),('before\n\u0600A next',7,9),
])
@pytest.mark.parametrize('selecting',[False,True])
def test_forward_word_navigation_leaves_a_cluster_split_by_regex_classes(text,start,expected,selecting):
    doc=m.DocumentModel(text); doc.move_to(start)
    doc.move('word-right',selecting)
    assert doc.cursor==expected
    assert doc.anchor==(start if selecting else None)
    doc.move('word-right',selecting)
    assert doc.cursor>expected


def test_every_forward_word_step_progresses_between_whole_clusters():
    text='A 👩\u200d💻 \u0600A 🇬🇧 e\u0301 क्\u200dष\n👨\u200d👩\u200d👧 tail'
    doc=m.DocumentModel(text)
    boundaries={0,*[match.end() for match in regex.finditer(r'\X',text)]}
    for start in sorted(boundaries):
        doc.move_to(start); origin=doc.cursor
        doc.move('word-right')
        assert doc.cursor in boundaries
        assert doc.cursor>origin if origin<len(text) else doc.cursor==origin


def test_deleting_a_pointed_zwj_selection_removes_one_whole_display_cluster():
    doc=m.DocumentModel('A 👩\u200d💻 Z')
    doc.select_word(2)
    assert doc.selected_text()=='👩\u200d💻'
    doc.delete(); assert doc.text=='A  Z'
    assert doc.undo() and doc.text=='A 👩\u200d💻 Z'
    assert doc.selected_text()=='👩\u200d💻'


def test_warm_unicode_word_selection_snaps_without_revisiting_hidden_prefix(monkeypatch):
    doc=m.DocumentModel('界e\u0301 '*100_000)
    doc.column_of(0,len(doc.text))
    original=m.GRAPHEMES; visits=0

    class Counted:
        def finditer(self,*args,**kwargs):
            nonlocal visits
            for match in original.finditer(*args,**kwargs):
                visits+=1
                yield match

    monkeypatch.setattr(m,'GRAPHEMES',Counted())
    doc.select_word(len(doc.text)-2)
    assert doc.selected_text()=='界e\u0301'
    assert visits<600
