'use strict';
if (location.protocol==='file:') {
// 离线样例。模型、作业和流程数据均为合成，不调用调度器。
window.towerFixture={
  layouts:[['100','100 条流 × 10 节点'],['10','10 条流 × 100 节点'],['1','1 条流 × 1,000 节点'],
    ['1000','1,000 条流 × 1 节点'],['small','10 条流 × 10 节点'],['single','1 条流 × 10 节点']],
  sample(layout,tick) {
    const count=layout==='small' ? 10:layout==='single' ? 1:Number(layout);
    const size=['small','single'].includes(layout) ? 10:1000/count;
    const flows=[];
    const words=[
      ['CoreStatus','Vector','Decoder','Matrix','Pipeline'],
      ['CoreMem','SRAM','Prefetch','Cache','Register'],
      ['Router','DMA','NoC','AXI','Link'],
      ['Trace','Arbiter','FIFO','Sync','Scheduler']
    ];
    const projects=['算力核心','存储系统','片上互连','系统验证'];
    const roles=['input_check','criteria','design','verification','gpt','gemini','mutants','debug','auditor','gpt'];
    const tasks=['1','2.criteria','3.1','3.2','3.plan.gpt','3.plan.gemini','3.mutants','3.5.debug','3.5.audit','3.exit.gpt'];
    const acts=['thinking','writing','tool','output','sending'];
    const parents=[[],[0],[1],[1],[2,3],[2,3],[4,5],[4,5],[6],[7,8]];
    for (let j=0;j<count;j++) {
      const group=count>=100 ? Math.floor(j/(count/4)):0;
      const name=words[group][j%5]+'_'+String(1+Math.floor(j%Math.max(25,count/4)/5)).padStart(2,'0');
      const k=String(j+1).padStart(3,'0');
      const stalled=j%17===6 || j===97,problem=!stalled && j%33===12;
      const failed=!stalled && !problem && j%51===16;
      const paused=!stalled && !problem && !failed && j%21===9;
      const end=failed || !stalled && !problem && !paused && j%11===2;
      const agents=[];
      const begin=(j*23+17)%9;
      let busy=0,done=0;
      for (let i=0;i<size;i++) {
        const r=i%10,n=j*size+i,zone=Math.floor(i/10);
        const step=(begin+zone*3+(end || stalled || problem || paused ? 0:Math.floor((tick+(j%5))/6)))%9;
        const inPair=[2,4].includes(step);
        const now=r===step || inPair && r===step+1 || size===1;
        const status=end ? 'DONE':now ? stalled ? 'WAITING':problem ? 'INFRA_ERROR':paused ? 'PAUSED':'RUNNING':
          r<step ? 'DONE':'PENDING';
        busy+=Number(status==='RUNNING');
        done+=Number(['DONE','INFRA_ERROR'].includes(status));
        const deps=parents[r].map(d=>'agent'+(n-r+d));
        agents.push({id:'agent'+n,role:roles[r],step:tasks[r],task:tasks[r],order:i,
          deps,attempt:1+Math.floor(j/8)%3,status,activity:acts[(n+Math.floor(tick/2))%acts.length]});
      }
      const status=end ? 'COMPLETE':paused ? 'PAUSED':stalled || problem ? 'NEEDS_HUMAN':'RUNNING';
      flows.push({key:'sample'+layout+'-'+k,run:'demo-flow-'+k,name,project:projects[group],flow:'collab',agents,
        demo:true,gates:[],epoch:0,status,done,total:size,verdict:end ? failed ? 'FAIL':'PASS':'',missing_units:0});
    }
    return {flows};
  }
};
}
