const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const html = fs.readFileSync('app/chat.html','utf8');
const matcher = require('../passage_match/passage_match.js');
const locate = (source, quote) => matcher.locatePassage([{page:1,items:[{str:source}]}],quote);
const quote = "with a 24 cm gap between the scanner’s mounting points, a completely vertical calibration was not always achievable";
for (const source of [quote.replace('’s', '’ s'), quote.replace('’','\''), quote.replace('’s', " ' s"), quote.replace('alignment', 'align\u00adment')]) {
  const m=locate(source,quote); assert.equal(m.status,'exact');
  assert.equal(m.ranges[0].first.off,0); assert.equal(m.ranges[0].last.off,source.length);
}
for(const source of [quote.replace('24','42'),quote.replace('not ',''),quote.replace('24','−24'),quote.replace('24','2.4'),quote.replace('24','24%'),quote.replace('24','24 ± 2')]) assert.equal(locate(source,quote).status,'not_found');
for(const [a,b] of [['p < .05','p > .05'],['x = −2','x = 2'],['1,250','1250'],["authors’ conclusions","authors’conclusions"]]) assert.equal(locate(a,b).status,'not_found');
assert.equal(locate('A ﬁne measurement','A fine measurement').status,'exact');
assert.equal(matcher.locatePassage([{page:1,items:[{str:'A careful',hasEOL:true},{str:'measurement.'}]}],'A careful measurement.').status,'exact');
// Run the actual view-switch functions with one persistent investigation DOM node.
const nodes={}; function node(id) {return nodes[id]={id,style:{},hidden:false,innerHTML:'',dataset:{},scrollTop:0,className:'',getAttribute(){return 'loaded'},setAttribute(){},removeAttribute(){}};}
for(const id of ['appraisalSection','appendixSection','reviewAudit','appraisalCompleteness','reportArea','evidenceCardsFrame','appraisalPrintBar','appendixPrintBar','outputAppraisal','outputEvidenceCards','outputAppendix','askArea','askMode','askInput','askContext','investigationPanel'])node(id);
nodes.askArea.scrollIntoView=()=>{}; nodes.askInput.focus=()=>{};
nodes.askInput.value='Where is randomisation described?'; nodes.askArea.answer='A preserved answer';
const ctx=vm.createContext({document:{getElementById:id=>nodes[id]},currentJobId:'abcdef123456',reviewView:'appraisal',reviewViewScroll:{appraisal:0,appendix:0},reviewLinks:{findings:[]},FINDING_ID:/^[SCPQN]\d+$/,evidenceCardsUrl:()=>'/cards',askModeChanged(){},refreshReviewerDecisions(){},esc:x=>String(x),BASE:''});
function load(name){const start=html.search(new RegExp('^(?:async )?function '+name+'\\(','m'));assert(start>=0);const tail=html.slice(start);const next=tail.slice(1).search(/\n(?:async )?function /);vm.runInContext(next<0?tail:tail.slice(0,next+1),ctx);}
for(const name of ['markReviewViewButtons','setReviewView','investigateFinding','renderAppraisalCompleteness','splitCriticalAppraisal'])load(name);
(async()=>{
 await ctx.setReviewView('cards');assert.equal(nodes.evidenceCardsFrame.hidden,false);
 ctx.investigateFinding('N1');assert.equal(ctx.reviewView,'cards');assert.equal(nodes.investigationPanel.open,true);
 assert.equal(nodes.askInput.value,'Where is randomisation described?');assert.equal(nodes.askArea.answer,'A preserved answer');
 await ctx.setReviewView('appraisal');assert.equal(nodes.reportArea.hidden,false);assert.equal(nodes.askArea.answer,'A preserved answer');
 ctx.renderAppraisalCompleteness({total:23,unresolved:6});assert.match(nodes.appraisalCompleteness.innerHTML,/23 preliminary/);assert.match(nodes.appraisalCompleteness.innerHTML,/6 of these/);assert.match(nodes.appraisalCompleteness.innerHTML,/observation-audit/);
 const raw='# Overall synopsis\n\n> **Incomplete observation accounting:** old warning\n\nActual synopsis.\n';const display=ctx.splitCriticalAppraisal(raw);assert(!display.appraisal.includes('old warning'));assert(display.audit.includes('old warning'));assert(display.appraisal.includes('Actual synopsis'));
 assert(html.includes("investigation.appendChild(document.getElementById('askArea'))"));
 assert(!html.slice(html.indexOf('function investigateFinding('),html.indexOf('function parseReviewHash(')).includes('fetch('));
 console.log('Revision 4 usability UI and localisation contracts passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
