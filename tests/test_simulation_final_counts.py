"""Execute counter callbacks without a browser to model late independent tweens."""
import json
import shutil
import subprocess

import pytest

from sp_sim2_viewer import build_simulation_html


@pytest.mark.parametrize('permit', [False, True])
@pytest.mark.parametrize('method', ['countUp', 'recountAfter'])
def test_late_counter_callbacks_cannot_overwrite_completed_counts(permit, method):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for the isolated JavaScript callback test')
    html = build_simulation_html('{"nodes":[],"edges":[]}')
    functions = html[html.index('function countUp('):html.index('function primeAfterCounts(')]
    finish = html[html.index('function finishPresentation('):html.index('function buildTimeline(')]
    setup = '''
const assert=require('node:assert/strict');
const callbacks=[];
const gsap={to(target, options){if(options.onUpdate)callbacks.push(()=>{target.v=3;options.onUpdate()});},fromTo(){}};
const element=()=>({style:{},textContent:'0',setAttribute(){},classList:{add(){}}});
const document={getElementById:()=>element(),dispatchEvent(){}};
const topo=['a'];
const nodesById={a:{pass_count:12,hold_count:1,fail_count:2,total_count:15,after_pass:32,after_hold:2,after_fail:4,after_total:38}};
const indEls={a:{g:element(),els:Object.fromEntries(['pass','hold','fail'].map(k=>[k,{num:element(),dot:element(),color:'green',target:nodesById.a[k+'_count']}]))}};
const boxes={a:{g:element(),rect:element()}},edgeEls={};
const structureBot=element(),validateBot=element(),judgeBot=element();
const st={textContent:'',dataset:{}},tl={kill(){}};
let finished=false,running=true,finishTimer=null,presentationStarted=performance.now();
function enableEndBoxNavigation(){}
function revealFinalJudgementLink(){}
'''
    verify = f'''
{method}('a');
callbacks.forEach(update=>update());
finishPresentation();
const expected=PERMIT_ENABLED?[32,2,4]:[12,1,2];
const values=()=>['pass','hold','fail'].map(k=>Number(indEls.a.els[k].num.textContent));
assert.deepEqual(values(),expected);
callbacks.forEach(update=>update());
assert.deepEqual(values(),expected,'late update overwrote a completed verdict count');
{method}('a');
callbacks.forEach(update=>update());
assert.deepEqual(values(),expected,'late counter start overwrote a completed verdict count');
'''
    code = f'const PERMIT_ENABLED={json.dumps(permit)};\n' + setup + functions + finish + verify
    completed = subprocess.run([node, '-e', code], capture_output=True, text=True, timeout=10)
    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize("permit", [True, False])
def test_document_judge_visits_references_before_publishing(permit):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js required for SVG motion test")
    html = build_simulation_html('{"nodes":[],"edges":[],"document_animation":true}')
    script = html[html.index("function playDocument()"):html.index("function begin()")]
    setup = """
const assert=require('node:assert/strict');
const rect={setAttribute(){}}, document={getElementById:()=>({classList:{add(){}}})};
const structureBot={style:{}},validateBot={style:{}},judgeBot={style:{}};
let next,done=false,finished=false,finishTimer,active,visits=[];
const performance={now:()=>0},requestAnimationFrame=f=>next=f,setTimeout=()=>0;
const finishPresentation=()=>done=true,MAX_PRESENTATION_SECONDS=12;
const topo=['a','b'],nodesById={},boxes={},indEls={},edgeEls={},st={},DATA={summary_only:[]};
const PNODE={},C_B=1,C_P=2,C_PU=3,C_NODE_STROKE=4,graphHeight=600,railY=770;
for(const [i,k] of ['structure','validate','judge','end','pharm','permit','sym','bio'].entries())
  PNODE[k]={x:150*i,rect};
for(const [i,id] of topo.entries()){
  nodesById[id]={_x0:200+400*i,_cy:200,label:id,pass_count:2,hold_count:0,fail_count:0};
  boxes[id]={rect:{...rect,style:{}},g:{style:{}}};
  const cell={num:rect,dot:rect};
  indEls[id]={g:{style:{}},els:{pass:cell,hold:cell,fail:cell}};
}
for(const b of [structureBot,validateBot,judgeBot])b.setAttribute=(_,v)=>b.position=v;
function chipGlow(key){visits.push(key)}
function chipDim(){}
"""
    verify = """
playDocument();
const expected=PERMIT_ENABLED?['pharm','permit','sym','bio']:['pharm','sym','bio'];
let completed=0;
for(let t=0;t<=12000;t+=10){
  next(t);
  const id=topo[completed];
  if(id && indEls[id].g.style.opacity){
    assert.deepEqual(visits,expected);
    const [x,y]=judgeBot.position.match(/-?[0-9.]+/g).map(Number);
    assert(Math.abs(x-(nodesById[id]._x0-70))<.01 && Math.abs(y-200)<.01);
    completed++;visits=[];
  }
}
assert(done);assert.equal(completed,2);
"""
    subprocess.run([node, "-e", "const PERMIT_ENABLED="+json.dumps(permit)+";"+setup+script+verify], check=True)
