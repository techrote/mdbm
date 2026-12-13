"""Aggregate visible decoration has a cadence budget independent of tracks."""
import copy
from dataclasses import replace

import pytest

import mdbm as m


def decorated(glyph=' ', width=80, height=24):
    canvas=m.Canvas(width,height,m.Ink('#ffffff','#000000'))
    canvas.fill(canvas.bounds,m.Ink('#ffffff','#000000'),glyph,plane=0)
    return canvas


def test_dense_changes_advance_only_at_half_second_boundaries():
    gate=m.DecorativeMotionGate(); previous=None; changes=[]
    for tick in range(31):
        canvas=decorated('█' if tick%2 else ' ')
        gate.apply(canvas,m.VisualContext(80,24,time=(tick+.25)/30),scene='same')
        if previous is not None:
            changes.append(canvas.changed(previous))
        previous=canvas
    assert sum(value>80*24//8 for value in changes)==2
    assert max(changes)==80*24


def test_gradual_wipe_is_compared_to_anchor_instead_of_previous_frame():
    gate=m.DecorativeMotionGate(); anchor=decorated(width=80,height=10)
    gate.apply(anchor,m.VisualContext(80,10),scene='same')
    for tick in range(1,15):
        canvas=decorated(width=80,height=10)
        canvas.cells[:tick*20]=[m.Cell('█',m.Ink('#ffffff','#000000'))]*(tick*20)
        held=gate.apply(canvas,m.VisualContext(80,10,time=tick/30),scene='same')
        assert canvas.changed(anchor)<=100
        assert held==(tick>5)


def test_sparse_motion_keeps_its_normal_frame_cadence():
    gate=m.DecorativeMotionGate(); previous=None; changes=[]
    for tick in range(15):
        canvas=decorated()
        canvas.put(tick,3,'*',m.Ink('#ffffff','#000000'))
        assert not gate.apply(canvas,m.VisualContext(80,24,time=tick/30),scene='same')
        if previous is not None: changes.append(canvas.changed(previous))
        previous=canvas
    assert changes==[2]*14


def test_host_content_and_newly_revealed_cells_are_never_rolled_back():
    gate=m.DecorativeMotionGate(); anchor=decorated()
    anchor.text(1,1,'Old',m.HOST_CHROME,100)
    anchor.text(1,2,'界',m.HOST_FOCUS,10)
    gate.apply(anchor,m.VisualContext(80,24),scene='same')
    canvas=decorated('█')
    canvas.text(1,2,'🙂',m.HOST_FOCUS,10)
    canvas.text(1,3,'New dialog',m.HOST_CHROME,200)
    expected=[(i,cell) for i,cell in enumerate(canvas.cells)
              if cell.plane>0 or anchor.cells[i].plane>0]
    assert gate.apply(canvas,m.VisualContext(80,24,time=.1),scene='same')
    assert all(canvas.cells[i]==cell for i,cell in expected)
    assert canvas.get(0,0).glyph==' '
    assert canvas.get(1,2).glyph=='🙂' and canvas.get(2,2).continuation
    assert canvas.get(1,1).glyph=='█'  # A dismissed overlay reveals current decoration.


@pytest.mark.parametrize('change',[
    {'depth':'16'},{'unicode':False},{'high_contrast':True},
    {'seed':99},{'session_seed':99},{'immersive':True},{'motion':'high'},
])
def test_appearance_changes_start_a_new_anchor(change):
    gate=m.DecorativeMotionGate(); ctx=m.VisualContext(80,24)
    gate.apply(decorated(),ctx,scene='same')
    canvas=decorated('█')
    assert not gate.apply(canvas,replace(ctx,time=.1,**change),scene='same')
    assert canvas.get(0,0).glyph=='█'


@pytest.mark.parametrize('change',[
    {'focus':'view'},{'active':False},{'dirty':True},
    {'cue':'save-success','cue_time':.09},
])
def test_automatic_state_and_cues_do_not_restart_the_cadence_gate(change):
    gate=m.DecorativeMotionGate(); ctx=m.VisualContext(80,24)
    gate.apply(decorated(),ctx,scene='same')
    canvas=decorated('█')
    assert gate.apply(canvas,replace(ctx,time=.1,**change),scene='same')
    assert canvas.get(0,0).glyph==' '


def test_geometry_or_theme_change_starts_a_new_anchor():
    gate=m.DecorativeMotionGate()
    gate.apply(decorated(),m.VisualContext(80,24),scene='old')
    fresh=decorated('█')
    assert not gate.apply(fresh,m.VisualContext(80,24,time=.1),scene='new')
    resized=decorated('X',width=40,height=12)
    assert not gate.apply(resized,m.VisualContext(40,12,time=.2),scene='new')
    assert len(gate._anchor)==40*12 and resized.get(0,0).glyph=='X'


@pytest.mark.parametrize('mode',['off','reduced'])
def test_disabled_motion_releases_retained_frame(mode):
    gate=m.DecorativeMotionGate()
    gate.apply(decorated(),m.VisualContext(80,24),scene='same')
    assert gate._anchor
    canvas=decorated('█')
    assert not gate.apply(canvas,m.VisualContext(80,24,time=.1,motion=mode),scene='same')
    assert gate._anchor==() and gate._key is None
    assert canvas.get(0,0).glyph=='█'


def density_theme():
    raw=copy.deepcopy(m.MINIMAL_THEME)
    raw['id']='density-probe'; raw['fps']=30
    raw['palette']['paper']='#000000'
    raw['styles']['probe']={'fg':'#ffffff','bg':'#000000'}
    raw['patterns']={'full':{'kind':'noise','glyphs':['█'],'density':0.0}}
    raw['layers']=[{'id':'full','slot':'outer','pattern':'full','style':'probe'}]
    raw['animations']=[{'id':'density','target':'layer.full','property':'density',
                        'values':[0.0,1.0]*15,'duration':1.0,'loop':True}]
    return m.ThemeCompiler().compile(raw)


def density_workspace(root, motion='normal'):
    raw=copy.deepcopy(m.DEFAULT_CONFIG)
    raw['application']['root']=str(root)
    raw['application']['state_directory']=str(root/'.mdbm')
    raw['appearance'].update(theme='minimal',motion=motion,seed=17)
    raw['session']['fps']=30
    workspace=m.Workspace(m.load_config(raw=raw))
    workspace.theme=density_theme(); workspace.painter=m.ThemePainter(workspace.theme)
    return workspace


def test_real_workspace_density_animation_is_bounded_and_editing_stays_live(tmp_path):
    workspace=density_workspace(tmp_path)
    try:
        previous=None; large=[]
        for tick in range(31):
            workspace.clock=(tick+.25)/30
            canvas=workspace.frame(80,24)
            if previous is not None:
                changed=sum(a!=b and a.plane==b.plane==0
                            for a,b in zip(canvas.cells,previous.cells))
                if changed>80*24//8: large.append(tick)
            previous=canvas
        assert large==[15,30]
        workspace.clock=1.1
        workspace.doc.insert('live edit')
        canvas=workspace.frame(80,24)
        assert 'live edit' in canvas.plain()
        assert workspace.show_cursor
        assert any(hit.command=='menu.file' for hit in workspace.hits)
    finally:
        workspace.store.close()


@pytest.mark.parametrize('mode',['off','reduced'])
def test_real_workspace_disabled_motion_is_stable(tmp_path,mode):
    workspace=density_workspace(tmp_path,motion=mode)
    try:
        a=workspace.frame(80,24)
        workspace.clock=9.9
        b=workspace.frame(80,24)
        assert a.cells==b.cells
        assert workspace._decorative_motion._anchor==()
    finally:
        workspace.store.close()
