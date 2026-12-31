const ABC='ABCDE',MAT='Matemática',LP='Língua Portuguesa',route='/api/afirmeplay/jogos/questoes';
const normalize=s=>String(s||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
const numAno=a=>Number(String(a).match(/^([1-9])(?:º? *(?:ano)?)?$/i)?.[1]);
function pic(src){
 if(!src)return '';
 if(typeof src!=='string'||src.length>2000000||!/^data:image\/(?:png|jpeg|webp);base64,[a-zA-Z0-9+/]+=*$/.test(src))throw Error('Imagem inválida. Use PNG, JPEG ou WebP embutido.');
 return src
}
function clean(q,i){
 const id=texto(q.id??('item-'+(i+1)),160),ano=numAno(q.ano??q.grade),d=texto(q.disciplina??q.subject);
 const disciplina=d==='Português'?LP:d, opts=q.alternativas??q.options, enunciado=texto(q.enunciado??q.prompt);
 const gabarito=texto(q.gabarito??(Number.isInteger(q.answer)?ABC[q.answer]:'')).toUpperCase();
 const imagens=q.imagens??q.images??[],imagensAlternativas=q.imagensAlternativas??q.optionImages??[];
 if(!id||!ano||![MAT,LP].includes(disciplina)||!enunciado||!Array.isArray(opts)||opts.length<2||opts.length>5||!opts.every(s=>typeof s==='string'&&s.trim())||gabarito.length!==1||!ABC.slice(0,opts.length).includes(gabarito)||!Array.isArray(imagens)||imagens.length>6||!Array.isArray(imagensAlternativas)||(imagensAlternativas.length&&imagensAlternativas.length!==opts.length))throw Error('Confira o item '+(i+1)+'. É necessário ter ano, componente, enunciado, de 2 a 5 opções e gabarito por letra.');
 const matriz={};
 for(const [campo,max] of [['descritor',160],['referencia',100],['foco',240]]){
   if(q[campo]==null)continue;
   if(typeof q[campo]!=='string'||q[campo].length>max)throw Error('Confira o campo '+campo+' do item '+(i+1)+'. Use texto com até '+max+' caracteres.');
   const v=q[campo].trim();if(v)matriz[campo]=v
 }
 return {id,ano,disciplina,...matriz,habilidade:texto(q.habilidade||q.skill||q.focus||'Sem código',180),texto:texto(q.texto??q.passage,60000),enunciado,alternativas:opts.map(a=>texto(a,10000)),gabarito,explicacao:texto(q.explicacao??q.explanation),imagens:imagens.map(pic),imagensAlternativas:imagensAlternativas.map(pic),origem:texto(q.origem,100),tema:texto(q.tema||q.topic,160),dificuldade:nomeNivel(texto(q.dificuldade||q.nivel,60))}
}
function validate(raw){
 const items=Array.isArray(raw)?raw:raw?.questoes;
 if(!Array.isArray(items)||!items.length||items.length>10000)throw Error('Envie entre 1 e 10.000 questões no formato do modelo.');
 const qs=items.map(clean);
 if(new Set(qs.map(q=>q.id)).size!==qs.length)throw Error('Existem identificadores de questão repetidos.');
 return qs;
}
seed.questoes=descompactar(seed);delete seed.figuras
function opcNivel(qs,n,todos=true){
 const lista=nivelLista(qs)
 return opt('',todos?'Todos os níveis':'Sem nível',n)+(todos&&lista.length?opt('@','Com nível definido',n):'')+
 lista.map(v=>opt(v,v,n)).join('')+(todos&&qs.some(q=>!q.dificuldade)?opt('-','Sem nível definido',n):'')
}
const iniciais=new WeakSet();
function iniciarBanco(){
 const inicio=seed.questoes.map(clean)
 if(seed.interno&&location.protocol==='http:')inicio.forEach(q=>iniciais.add(q))
 return inicio
}
let source=seed.nome,bank=iniciarBanco(),selected=new Set(),bf=filtrosIniciais(), pending=null,remoteBusy=false,returnSetup=null;
let personal=isHost?[]:read('pessoais',[]);
if(personal.length){try{const adds=validate(personal);bank=bank.filter(q=>!adds.some(a=>a.id===q.id)).concat(adds)}catch{personal=[]}}
function download(data,name,type){
 const a=document.createElement('a'),url=URL.createObjectURL(new Blob([data],{type}));
 a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),15000)
}
function jsonFile(qs,n){download(JSON.stringify(qs.length>450?empacotar(qs):{versao:1,questoes:qs},null,2),n+'.json','application/json')}
function saveHTML(qs,g=null,config=null){
 if(!qs.length)return toast('Carregue as questões primeiro.');
 const nome=g===null?'AfirmePlay_Jogos':games[g][5];
 const snapshot={...(qs.length>450?empacotar(qs):{questoes:qs}),single:g,nome:source,config,key:'offline-'+Date.now()};
 const clone=document.documentElement.cloneNode(true);
 for(const id of ['root','modal','toast'])clone.querySelector('#'+id).replaceChildren();
 clone.querySelector('#modal').removeAttribute('open');clone.querySelector('#toast').className='';
 clone.querySelector('#data').textContent=JSON.stringify(snapshot).replaceAll('<','\\u003c');
 clone.querySelector('title').textContent=g===null?'AfirmePlay • Jogos do Conhecimento':games[g][0]+' • AfirmePlay';
 download('<!doctype html>\n'+clone.outerHTML,nome+'.html','text/html;charset=utf-8');close();toast('HTML pronto. Abra o arquivo salvo para jogar offline.')
}
function years(qs){return uniq(qs.map(q=>q.ano)).sort((a,b)=>a-b)}
const yearOptions=(a,v)=>a.map(n=>opt(n,n+'º ano',v)).join('');
const discOptions=(v,all='Ambos')=>opt('',all,v)+[LP,MAT].map(d=>opt(d,d,v)).join('');
// D1, por exemplo, pode ter sentidos diferentes conforme o componente e a matriz.
function filtrosIniciais(){return {ano:'',disc:'',term:'',origem:'',nivel:'',hab:[],desc:'',p:0}}
function chaveDesc(q){return q.descritor?JSON.stringify([q.disciplina,q.referencia||'',q.descritor]):''}
function incluiDesc(q,k){return !k||(k==='com'?!!q.descritor:k==='sem'?!q.descritor:chaveDesc(q)===k)}
function codigos(q,comFoco=false){
 return [q.habilidade,q.descritor,q.referencia,q.dificuldade,comFoco?q.foco:''].filter(Boolean).join(' · ')
}
function listaDesc(qs,el,k,hint){
 const mapa=new Map();let qt=0;
 for(const q of qs){
   const id=chaveDesc(q);if(!id)continue;
   const d=mapa.get(id)||{q,n:0};if(!d.q.foco&&q.foco)d.q=q;
   d.n++;qt++;mapa.set(id,d)
 }
 const itens=[...mapa].sort(([,a],[,b])=>a.q.disciplina.localeCompare(b.q.disciplina,'pt-BR')||
  (a.q.referencia||'').localeCompare(b.q.referencia||'','pt-BR',{numeric:true})||
  a.q.descritor.localeCompare(b.q.descritor,'pt-BR',{numeric:true}));
 const atual=(mapa.has(k)||(k==='com'&&qt)||(k==='sem'&&qt<qs.length))?k:'';
 el.innerHTML=opt('','Todos ('+qs.length+')',atual)+(qt?opt('com','Com descritor ('+qt+')',atual):'')+
  (qs.length>qt?opt('sem','Sem descritor ('+(qs.length-qt)+')',atual):'')+
  itens.map(([id,{q,n}])=>opt(id,[q.descritor,q.referencia,q.disciplina===LP?'LP':'Mat.',q.foco].filter(Boolean).join(' · ')+' ('+n+')',atual)).join('');
 const detalhe=mapa.get(atual)?.q;
 hint.textContent=detalhe?[detalhe.descritor,detalhe.referencia,detalhe.disciplina,detalhe.foco].filter(Boolean).join(' · '):'';
 hint.hidden=!hint.textContent;
 el.disabled=!qt&&!atual;
 return atual
}
function bankScreen(reset=true){
 page='bank';if(reset)bf=filtrosIniciais();
 screen('<div class="row between"><div><h1>Banco de questões</h1><p class="muted">'+e(source)+' · '+bank.length+(bank.length===1?' questão':' questões')+'</p></div><div class="row">'+btn('new','Criar questão','plus')+(isHost?btn('sync','Conectar ao AfirmePlay','cloud','blue'):btn('bancoAjuda','Como importar','help','blue'))+'</div></div>'+
 '<section class="panel"><div class="row between"><div class="row">'+btn('import','Importar Word ou JSON','upload','minor')+(servidorSala?'<a href="/modelo.docx" class="btn minor av-local" download="exemplo.docx">Modelo Word</a>':'')+btn('example','Modelo JSON','download','minor')+btn('export','Exportar seleção','download','minor','','id="exportar"')+'</div>'+(isHost?btn('sync','Recarregar do sistema','resume','link minor'):btn('restore','Voltar ao acervo inicial','resume','link minor'))+'</div>'+
 '<div class="filters"><label class="field">Pesquisar<input type="search" id="busca" placeholder="Palavra, código ou ID" value="'+e(bf.term)+'"></label>'+field('Ano','fano',opt('','Todos',bf.ano)+yearOptions(years(bank),bf.ano))+field('Componente','fdisc',discOptions(bf.disc,'Todos'))+field('Origem','forig',opt('','Todas',bf.origem)+uniq(bank.map(x=>x.origem||source)).map(x=>opt(x,x,bf.origem)).join(''))+'</div>'+
 '<div class="matriz-filtros">'+field('Habilidade BNCC ou tópico','fhab','')+field('Descritor e matriz','fdesc','','aria-describedby="fdescInfo"')+field('Nível de aprendizagem','fnivel',opcNivel(bank,bf.nivel))+btn('resetFilters','Limpar filtros',null,'minor')+'</div><div class="matriz-info" id="fdescInfo" hidden></div>'+
 '<div id="listing"></div></section><p class="note">A seleção vale para qualquer jogo. Sem seleção manual, todas as questões do banco ficam disponíveis. As edições afetam somente a cópia local. Exporte o JSON para guardar as alterações.</p>','bank');refreshBankMatrix();listBank();
}
function bancoBase(){
 return bank.filter(q=>porNivel(q,bf.nivel)&&(!bf.ano||q.ano==bf.ano)&&(!bf.disc||q.disciplina===bf.disc)&&(!bf.origem||(q.origem||source)===bf.origem))
}
function porHabilidade(q,lista){return !lista.length||lista.includes(q.habilidade)}
function refreshBankMatrix(){
 const base=bancoBase(),validas=new Set(base.map(q=>q.habilidade));
 bf.hab=bf.hab.filter(h=>validas.has(h));
 bf.desc=listaDesc(base.filter(q=>porHabilidade(q,bf.hab)),$('fdesc'),bf.desc,$('fdescInfo'));
 const freq=new Map();
 for(const q of base)if(incluiDesc(q,bf.desc))freq.set(q.habilidade,(freq.get(q.habilidade)||0)+1);
 bf.hab=bf.hab.filter(h=>freq.has(h));
 const sel=JSON.stringify(bf.hab);
 $('fhab').innerHTML=opt('[]','Todas',sel)+(bf.hab.length>1?opt(sel,bf.hab.length+' habilidades selecionadas',sel):'')+
  [...freq].sort(([a],[b])=>a.localeCompare(b,'pt-BR',{numeric:true})).map(([h,n])=>opt(JSON.stringify([h]),h+' ('+n+')',sel)).join('')
}
function filtered(){
 const term=normalize(bf.term.trim());
 return bancoBase().filter(q=>incluiDesc(q,bf.desc)&&porHabilidade(q,bf.hab)&&(!term||normalize([q.id,codigos(q,true),q.texto,q.enunciado,q.tema].join(' ')).includes(term)))
}
function listBank(){
 const xs=filtered(),n=10,pages=Math.max(1,Math.ceil(xs.length/n));bf.p=Math.max(0,Math.min(bf.p,pages-1));const start=bf.p*n;
 $('listing').innerHTML='<div class="row between bankcount"><b>'+xs.length+(xs.length===1?' encontrada · ':' encontradas · ')+selected.size+(selected.size===1?' selecionada':' selecionadas')+'</b><div class="row">'+btn('select','Selecionar filtradas',null,'minor','',xs.length?'':'disabled')+btn('clear','Limpar',null,'minor')+btn('use','Escolher jogo','game','minor blue')+'</div></div>'+
 xs.slice(start,start+n).map(q=>{let i=bank.indexOf(q);return '<div class="qrow"><input type="checkbox" data-q="'+i+'" aria-label="Selecionar questão '+e(q.id)+'" '+(selected.has(q.id)?'checked':'')+'><button data-action="view" data-i="'+i+'"><small>'+q.ano+'º ano · '+e(q.disciplina)+' · '+e(codigos(q,true))+'</small>'+(q.texto?'<span class="amostra">'+e(q.texto.slice(0,118))+(q.texto.length>118?'…':'')+'</span>':'')+'<b>'+e(q.enunciado)+'</b></button>'+ib('edit','Editar questão','edit',i)+'</div>'}).join('')+
 (xs.length?'<div class="row between pager">'+btn('prev','Anterior','back','minor','',!bf.p?'disabled':'')+'<span>'+(bf.p+1)+' / '+pages+'</span>'+btn('nextpage','Próxima','next','minor','',bf.p>=pages-1?'disabled':'')+'</div>':'<p class="muted">Nenhuma questão encontrada. Ajuste os filtros ou importe questões.</p>');
 $('exportar').textContent=selected.size?'Exportar seleção':'Exportar banco';$('exportar').disabled=!bank.length
}
function useBank(){
 if(!bank.length)return toast('Carregue as questões antes de jogar.');
 if(!selected.size&&!filtered().length)return toast('Ajuste os filtros para encontrar questões.');
 if(returnSetup){let [g,d]=returnSetup;returnSetup=null;return setup(g,d)}
 if(single!==null)return setup(single);
 pop('Escolha o jogo','<div class="picker">'+games.map((g,i)=>'<button data-action="setup" data-i="'+i+'">'+art(i)+'<b>'+g[0]+'</b>'+ic('next')+'</button>').join('')+'</div>')
}
function newBank(qs,label){bf=filtrosIniciais();bank=qs;source=label;selected.clear();personal=[];close();bankScreen();toast(bank.length+(bank.length===1?' questão disponível.':' questões disponíveis.'))}
let waitingForYear=null;
let tipoImportado='Arquivo JSON';
function importPreview(raw,year=0,avisos=[],tipo='Arquivo JSON'){
 tipoImportado=tipo;
 let add=descompactar(raw);
 if(raw?.formato==='afirme-copa-questoes'){
 const old=new Map([...seed.questoes,...bank].map(q=>[q.id,q]));
 const legacy=(raw.alteracoes||[]).map(q=>{
  const ref=old.get(q.id);
  return {...q,ano:ref?.ano||q.ano||q.grade,habilidade:ref?.habilidade||q.skill,descritor:ref?.descritor??q.descritor,referencia:ref?.referencia??q.referencia,foco:ref?.foco??q.foco,imagens:ref?.imagens||q.images,imagensAlternativas:ref?.imagensAlternativas||q.optionImages}
 });
 add=[...(add||[]),...legacy];
 const missing=add.filter(q=>!numAno(q.ano||q.grade)).length;
 if(missing&&!year){
  waitingForYear=raw;
  return pop('Ano escolar da Copa','<p>'+missing+' questão(ões) sem ano no arquivo antigo. Selecione o ano para esses itens. As questões já identificadas manterão o ano de origem.</p>'+field('Ano escolar','legacyYear',yearOptions(range(9).map(i=>i+1),5))+'<div class="actions row">'+btn('legacy','Continuar','next','blue')+'</div>')
 }
 add=add.map(q=>({...q,ano:numAno(q.ano||q.grade)||year}));
 waitingForYear=null
}
 if(raw?.formato==='murici-natal-questoes'&&Array.isArray(raw.excluidas))add=add.filter(q=>!raw.excluidas.includes(q.id));
 pending=validate(add);
 const keys=new Set(pending.map(q=>q.id)),count=bank.filter(q=>keys.has(q.id)).length;
 const notas=avisos.length?'<div class="av-alertas"><b>Confira antes de importar</b><ul>'+avisos.slice(0,15).map(t=>'<li>'+e(t)+'</li>').join('')+'</ul>'+(avisos.length>15?'Mais '+(avisos.length-15)+' avisos.':'')+'</div>':'';
 pop('Importar questões',notas+'<p>'+pending.length+(pending.length===1?' questão válida. ':' questões válidas. ')+(count===1?'1 ID coincide':count+' IDs coincidem')+' com o banco atual.</p><p>Você pode usar só o arquivo ou atualizar e incluir questões pelo ID. A troca vale nesta sessão. Baixe o catálogo para guardar o novo acervo.</p><div class="actions row">'+btn('replace','Usar só o arquivo')+btn('merge','Atualizar e incluir','plus','blue')+'</div>')
}
function syncDialog(){
 pop('Banco do AfirmePlay','<p>'+(/^https?:$/.test(location.protocol)?'Carregue o recorte autorizado da sua conta. O banco recebido substituirá o acervo desta sessão.':'Este HTML está aberto como arquivo. Para consultar o servidor, abra o módulo dentro do AfirmePlay. Sem internet, importe um JSON exportado no sistema.')+'</p>'+
 '<div class="two">'+field('Ano','apiAno',opt('','Todos','')+yearOptions(range(9).map(i=>i+1),''))+field('Componente','apiDisc',discOptions('','Todos'))+'</div><p class="note">A opção online exige o conector instalado no mesmo domínio do sistema.</p><div id="syncmsg" class="error" role="status"></div><div class="row actions">'+btn('import','Importar Word ou JSON','upload')+btn('fetch','Carregar do sistema','cloud','blue','','id="fetchbtn" '+(!/^https?:$/.test(location.protocol)?'disabled':''))+'</div>')
}
async function fetchBank(ano='',disc=''){
 if(remoteBusy)return;
 remoteBusy=true;const msg=$('syncmsg'),go=$('fetchbtn');
 if(go)go.disabled=true;
 const all=[],seen=new Set();let cur='',size=0;
 try{
 do{
 if(msg)msg.textContent='Carregando… '+all.length+' questões';
 const url=new URL(route,location.origin);url.searchParams.set('limite','100');
 if(ano)url.searchParams.set('ano',ano);
 if(disc)url.searchParams.set('disciplina',disc);
 if(cur)url.searchParams.set('cursor',cur);
 const c=new AbortController(),t=setTimeout(()=>c.abort(),20000);let data;
 try{const response=await fetch(url,{credentials:'same-origin',mode:'same-origin',cache:'no-store',headers:{Accept:'application/json'},signal:c.signal,redirect:'error'});
 if(!response.ok)throw Error([401,403].includes(response.status)?'Entre no AfirmePlay com um perfil autorizado.':'O conector não respondeu. Verifique a instalação da rota no AfirmePlay ('+response.status+').');
 const blob=await response.blob();size+=blob.size;if(size>50000000)throw Error('A seleção excede 50 MB. Filtre por ano ou componente.');
 data=JSON.parse(await blob.text())}finally{clearTimeout(t)}
 const rows=Array.isArray(data)?data:data.questoes;
 if(!Array.isArray(rows))throw Error('O servidor não enviou uma lista de questões.');
 for(const q of rows)all.push(q);
 cur=data.proximoCursor||'';
 if(all.length>10000||seen.has(cur)||typeof cur!=='string'||(cur&&!rows.length)||seen.size>1000)throw Error('Confira a paginação e filtre o banco para até 10.000 itens.');
 seen.add(cur);
 }while(cur);
 const qs=validate(all);
 if(qs.some(q=>(ano&&q.ano!=ano)||(disc&&q.disciplina!==disc)))throw Error('O servidor retornou itens fora do filtro solicitado. Verifique os parâmetros da consulta.');
 if(msg&&(!msg.isConnected||!dlg.open))return;
 newBank(qs,'Servidor AfirmePlay');
 if(isHost&&!returnSetup)home()
 }catch(err){const s=err instanceof SyntaxError||err instanceof TypeError||err.name==='AbortError'?'Não foi possível ler o banco. Confira a conexão, a sessão e a rota da API.':err.message;
 if(msg)msg.textContent=s;else toast(s)}finally{remoteBusy=false;if(go)go.disabled=false}
}
function editor(index=-1){
 let q=bank[index]||{ano:5,disciplina:MAT,alternativas:['','','',''],gabarito:'A'};
 const txt=(label,k,val='',area=false)=>'<label class="field">'+label+(area?'<textarea rows="3" id="'+k+'">'+e(val)+'</textarea>':'<input id="'+k+'" value="'+e(val)+'">')+'</label>';
 pop(index<0?'Criar questão':'Editar questão','<div class="two">'+field('Ano','edano',yearOptions(range(9).map(i=>i+1),q.ano))+field('Componente','eddisc',[LP,MAT].map(d=>opt(d,d,q.disciplina)).join(''))+'</div><div class="stack">'+txt('Habilidade BNCC ou tópico','edhab',q.habilidade)+'<div class="matriz-edicao">'+txt('Descritor','eddesc',q.descritor)+txt('Matriz de referência','edref',q.referencia)+'</div>'+txt('Foco do descritor','edfoco',q.foco)+field('Nível de aprendizagem','ednivel',opcNivel([...niveisAFP.map(dificuldade=>({dificuldade})),q],q.dificuldade,false))+txt('Texto de apoio','edtexto',q.texto,true)+txt('Enunciado','eden',q.enunciado,true)+q.alternativas.map((a,i)=>txt('Alternativa '+ABC[i],'edop'+i,a)).join('')+field('Gabarito','edgab',q.alternativas.map((a,i)=>opt(ABC[i],ABC[i],q.gabarito)).join(''))+txt('Explicação','edexp',q.explicacao,true)+'</div><div class="error" id="editerror"></div><div class="actions row">'+btn('saveq','Salvar questão','ok','blue',index)+'</div>')
}
function saveQ(i){
 let original=bank[i];
 try{
 const q=clean({...original,id:original?.id||'local-'+Date.now(),ano:$('edano').value,disciplina:$('eddisc').value,habilidade:$('edhab').value,descritor:$('eddesc').value,referencia:$('edref').value,foco:$('edfoco').value,dificuldade:$('ednivel').value,texto:$('edtexto').value,enunciado:$('eden').value,alternativas:range(original?.alternativas.length||4).map(j=>$('edop'+j).value),gabarito:$('edgab').value,explicacao:$('edexp').value,origem:'Edição local'},0);
 if(i<0)bank.unshift(q);else bank[i]=q;
 personal=personal.filter(x=>x.id!==q.id).concat(q);close();bankScreen();
 const saved=!isHost&&source===seed.nome&&write('pessoais',personal);
 toast(saved?'Questão salva neste navegador.':'Alteração nesta sessão. Exporte o banco para guardar.')
 }catch(err){$('editerror').textContent=err.message}
}
