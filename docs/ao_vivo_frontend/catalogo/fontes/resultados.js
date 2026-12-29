function finish(){
 stopClock();close();
 if(!m.logs.length){m=null;persist();home();return}
 const out={g:m.g,turma:m.turma,from:m.from,started:m.started,ended:Date.now(),total:m.qs.length,names:m.names,config:{g:m.g,turma:m.turma,n:m.n,names:m.names,ano:m.ano,disc:m.disc,habilidades:m.habilidades,filtroDescritor:m.filtroDescritor,nivel:m.nivel,total:m.total,tempo:m.tempo,gol:m.gol,defesa:m.defesa},
 logs:m.logs.map(l=>{const q=m.qs[l.idx];return {...l,ano:q.ano,disciplina:q.disciplina,habilidade:q.habilidade,descritor:q.descritor,dificuldade:q.dificuldade,referencia:q.referencia,foco:q.foco,question:q.enunciado,answer:q.gabarito,exp:q.explicacao}})};
 history.unshift(out);history=history.slice(0,20);m=null;persist();
 if(!isHost&&!write('resultados',history)){toast('Histórico nesta sessão. Exporte o relatório antes de fechar.')}
 results(0);celebrate();sfx('cheer');sfx('coin',.81,1.1,.04)
}
const fmt=d=>new Date(d).toLocaleString('pt-BR',{dateStyle:'short',timeStyle:'short'});
function metric(out){const n=out.logs.length,ac=out.logs.filter(l=>l.ok).length;return {n,ac,pct:Math.round(100*ac/n)}}
function historyScreen(){
 page='history';
 screen('<div class="row between"><h1>Resultados</h1>'+(history.length?btn('clearhist','Limpar histórico',null,'minor'):'')+'</div>'+
 '<p class="muted">'+(isHost?'Histórico desta sessão. Ao sair, salve o relatório que quiser conservar.':'Até 20 partidas neste navegador. Use a planilha ou o PDF para guardar uma cópia.')+'</p>'+
 (history.length?'<div class="panel">'+history.map((r,i)=>{let s=metric(r);return '<div class="row between hist"><div><h3>'+games[r.g][0]+(r.turma?' · '+e(r.turma):'')+'</h3><p class="muted">'+fmt(r.ended)+' · '+r.names.length+' equipe(s)</p></div><b>'+s.ac+' de '+s.n+' acertos · '+s.pct+'%</b>'+btn('result','Ver relatório','chart','minor',i)+'</div>'}).join('')+'</div>':'<div class="empty">'+ic('trophy',50)+'<h2>Ainda não há resultados</h2><p>Complete uma partida para conferir o desempenho de cada equipe e as habilidades que precisam de revisão.</p>'+btn('home','Escolher jogo','game','blue')+'</div>'))
}
function results(i){
 page='result';let r=result=history[i],s=metric(r),ranking=r.names.map((nm,j)=>stats(r,j)).sort((a,b)=>b.pts-a.pts);
 function resumo(byDesc){
   const map=new Map();
   for(const l of r.logs){
    if(byDesc&&!l.descritor)continue;
    const k=JSON.stringify([l.ano,l.disciplina,l.dificuldade,byDesc?chaveDesc(l):l.habilidade]);
    const u=map.get(k)||{q:l,ac:0,n:0};
    u.n++;if(l.ok)u.ac++;map.set(k,u)
   }
   const grupos=[...map.values()].sort((a,b)=>a.ac/a.n-b.ac/b.n);
   if(!grupos.length)return '';
   const n=grupos.reduce((s,g)=>s+g.n,0);
   const nota=byDesc?'Jogadas com descritor informado · '+n+' de '+s.n+'.':'Os menores percentuais aparecem primeiro para orientar a revisão.';
   return '<div class="panel"><h2>Acertos por '+(byDesc?'descritor':'habilidade')+'</h2><p class="muted">'+nota+'</p>'+grupos.map(({q,ac,n})=>{
     const pct=Math.round(100*ac/n);
     const titulo=byDesc?[q.descritor,q.referencia].filter(Boolean).join(' · '):q.habilidade;
     return '<div class="skillrow"><div><strong>'+e(titulo)+'</strong><small>'+q.ano+'º ano · '+e(q.disciplina)+(q.dificuldade?' · '+e(q.dificuldade):'')+'</small>'+(byDesc&&q.foco?'<small>'+e(q.foco)+'</small>':'')+'</div><div class="progress"><i style="width:'+pct+'%;background:'+(pct<50?'#ec4967':pct<80?'#f4ac22':'#0ab079')+'"></i></div><b>'+ac+'/'+n+' · '+pct+'%</b></div>'
   }).join('')+'</div>'
 }
 const champs=ranking.filter(x=>x.pts===ranking[0].pts).map(x=>e(x.name)).join(' e '),partial=s.n<r.total;
 const top=r.names.length===1?s.pct+'% de acertos':(partial?'Placar parcial':ranking[0].pts===ranking[1].pts?'Empate entre '+champs:'Vitória de '+champs+'!');
 screen('<div class="row between noprint">'+btn('history','Resultados','back','link')+'<div class="row">'+btn('csv','Planilha CSV','download')+btn('print','Imprimir / PDF','print','blue')+'</div></div>'+
 '<section class="reporthead"><div>'+ic('trophy',38)+'<h1>'+top+'</h1><p>'+games[r.g][0]+' · '+fmt(r.ended)+'</p><small>'+(r.turma?e(r.turma)+' · ':'')+e(r.from)+(partial?' · Encerrada antes do fim':'')+'</small></div><div><b>'+s.ac+' / '+s.n+'</b><span>Acertos da turma · '+s.pct+'%</span></div></section>'+
 '<div class="panel"><h2>Placar das equipes</h2><div class="tablewrap"><table><thead><tr><th>Equipe</th><th>Pontos</th><th>Acertos</th><th>%</th></tr></thead><tbody>'+ranking.map(x=>'<tr><td>'+team(r,x.i)+'</td><td><b>'+x.pts+'</b></td><td>'+x.ac+' de '+x.n+'</td><td>'+(x.n?Math.round(100*x.ac/x.n)+'%':'—')+'</td></tr>').join('')+'</tbody></table></div><p class="muted">Os pontos definem o placar do jogo. O percentual considera apenas as respostas corretas.</p></div>'+
 resumo(false)+resumo(true)+
 '<section class="panel"><h2>Revisão das jogadas</h2>'+r.logs.map((l,j)=>'<details><summary>'+e(r.names[l.team])+' · '+(j+1)+'ª jogada · '+(l.ok?'Acertou':l.timeout?'Tempo esgotado':'Revisar')+' · '+l.pts+' pts</summary><p>'+e(l.question)+'</p><p>Marcação '+(ABC[l.ans]||'—')+' · Gabarito '+l.answer+' · '+e(codigos(l,true))+'</p><p>'+e(l.exp)+'</p></details>').join('')+'</section>'+
 '<div class="row actions noprint">'+btn('home','Jogos','game')+btn('replay','Jogar novamente','resume','blue')+'</div>','report')
}
function csv(){
 const r=result;const fields=['Jogo','Data','Turma ou escola','Equipe','Jogada','Número','ID','Ano','Componente','Habilidade','Descritor','Matriz de referência','Foco','Enunciado','Marcação','Gabarito','Acertou','Tempo esgotado','Desafio','Pontos','Nível de aprendizagem'];
 const rows=r.logs.map((l,i)=>[games[r.g][0],fmt(r.ended),r.turma,r.names[l.team],i+1,l.num+1,l.id,l.ano,l.disciplina,l.habilidade,l.descritor,l.referencia,l.foco,l.question,ABC[l.ans]||'',l.answer,l.ok?'Sim':'Não',l.timeout?'Sim':'Não',l.action,l.pts,l.dificuldade]);
 function cell(v){const s=String(v??'');return '"'+(/^[\s\p{Cf}\p{Cc}]*[=@+\-＝＠＋－]/u.test(s)?"'":'')+s.replaceAll('"','""')+'"'}
 download('\ufeff'+[fields,...rows].map(row=>row.map(cell).join(';')).join('\r\n'),'AfirmePlay_'+games[r.g][5]+'.csv','text/csv;charset=utf-8')
}
