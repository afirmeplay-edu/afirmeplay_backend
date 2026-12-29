// Leitor local do modelo de cadastro de questões do AfirmePlay (Word Open XML).
// Apenas o corpo do documento, seus relacionamentos de imagem e os arquivos de mídia referenciados.
async function lerWordAfirme(file) {
  'use strict';
  const recusar = msg => { throw new Error(msg); };
  const valido = (ok, msg) => { if (!ok) recusar(msg || 'O documento está incompleto. Salve novamente no formato DOCX.'); };
  const utf8 = new TextDecoder('utf-8', {fatal:true});
  const cod = new TextEncoder();
  const limpar = s => s.trim().normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const letras = 'ABCDE';
  const ids = {
  "series": {
    "1": "391ed6e8-fc45-46f8-8e4c-065005d2329f",
    "2": "74821122-e632-4301-b6f5-42b92b802a55",
    "3": "ea1ed64b-c9f5-4156-93b2-497ecf9e0d84",
    "4": "b8cdea4d-22fe-4647-a9f3-c575eb82c514",
    "5": "f5688bb2-9624-487f-ab1f-40b191c96b76",
    "6": "75bea034-3427-4e98-896d-23493d36a84e",
    "7": "4128c187-5e33-4ff9-a96d-e7eb9ddbe04e",
    "8": "b6760b9b-2758-4d14-a650-c3a30c0aeb3b",
    "9": "3c68a0b5-9613-469e-8376-6fb678c60363"
  },
  "disciplinas": {
    "Matemática": "44f3421e-ca84-4fe5-a449-a3d9bfa3db3d",
    "Português": "4d29b4f1-7bd7-42c0-84d5-111dc7025b90"
  }
};
  const crcTab = Uint32Array.from({length:256}, (_,v) => {
    for (let i=0;i<8;i++) v=(v>>>1)^((v&1)?0xedb88320:0);
    return v;
  });
  function crc(bytes) {
    let v=0xffffffff;
    for (let i=0;i<bytes.length;i++) v=(v>>>8)^crcTab[(v^bytes[i])&255];
    return (v^0xffffffff)>>>0;
  }
  valido(file && typeof file.arrayBuffer==='function' && file.size>=22 && file.size<=25000000,
    'Escolha um DOCX de até 25 MB. Se necessário, divida o arquivo por série ou habilidade.');
  const bytes = new Uint8Array(await file.arrayBuffer()), dv = new DataView(bytes.buffer), n = bytes.length;
  const u16 = p => dv.getUint16(p,true), u32 = p => dv.getUint32(p,true);
  const entries = new Map();
  let fim=n-22;
  while (fim>=Math.max(0,n-65557) && (u32(fim)!==0x06054b50 || fim+22+u16(fim+20)!==n)) fim--;
  valido(fim>=Math.max(0,n-65557) && !u16(fim+4) && !u16(fim+6),
    'Abra um documento do Word no formato DOCX, sem senha.');
  const qtd=u16(fim+10), inicio=u32(fim+16);
  valido(qtd>0 && qtd<=5000 && u16(fim+8)===qtd && inicio+u32(fim+12)===fim, 'Estrutura DOCX não suportada ou grande demais.');
  let pos=inicio, soma=0;
  for(let i=0;i<qtd;i++) {
    valido(pos+46<=fim && u32(pos)===0x02014b50);
    const offset=u32(pos+42), modo=u16(pos+10), packed=u32(pos+20), size=u32(pos+24);
    const len=u16(pos+28), a=pos+46;
    valido(len>0 && len<=2048 && a+len<=fim && !(u16(pos+8)&1), 'Documento protegido ou com estrutura incompatível.');
    const name=utf8.decode(bytes.subarray(a,a+len));
    valido(!entries.has(name) && !name.includes('\\') && !/(^|\/)\.\.?(\/|$)/.test(name) && !name.startsWith('/'));
    valido(!/(vbaProject\.bin|vbaData\.xml)$/i.test(name), 'Salve o arquivo como DOCX sem macros.');
    soma+=size;
    valido(soma<=80000000,'O DOCX ultrapassa 80 MB descompactado. Divida-o em arquivos menores.');
    entries.set(name,{offset,modo,packed,size,crc:u32(pos+16)});
    pos=a+len+u16(pos+30)+u16(pos+32);
  }
  valido(pos===fim && entries.has('[Content_Types].xml') && entries.has('word/document.xml'), 'Arquivo incompatível. Selecione um DOCX de cadastro de questões.');
  async function abrir(name, max) {
    const e=entries.get(name);
    valido(e && e.size<=max, 'Parte ausente ou grande demais no DOCX.');
    const p=e.offset;
    valido(p+30<=inicio && u32(p)===0x04034b50 && u16(p+8)===e.modo && !(u16(p+6)&1));
    const a=p+30+u16(p+26)+u16(p+28);
    valido(a+e.packed<=inicio && utf8.decode(bytes.subarray(p+30,p+30+u16(p+26)))===name);
    let data=bytes.subarray(a,a+e.packed);
    if(e.modo===8) {
      let inflater;
      try { inflater=new DecompressionStream('deflate-raw'); }
      catch { recusar('Para abrir DOCX, use uma versão atual do Chrome ou do Edge.'); }
      const stream=new Blob([data]).stream().pipeThrough(inflater).getReader();
      const buf=new Uint8Array(e.size);
      let t=0;
      try {
        for(;;){
          const {done,value}=await stream.read();
          if(done) break;
          if(t+value.length>e.size){await stream.cancel();recusar('Tamanho incorreto.');}
          buf.set(value,t); t+=value.length;
        }
      } catch { recusar('Falha ao descompactar o DOCX. Salve outra cópia no Word.'); }
      valido(t===e.size);data=buf;
    } else valido(e.modo===0, 'Compressão incompatível. Salve o documento como DOCX no Word.');
    valido(data.length===e.size && crc(data)===e.crc);
    return data;
  }
  async function xml(name, limite){
    const raw=utf8.decode(await abrir(name,limite));
    valido(!/<!\s*(?:DOCTYPE|ENTITY)\b|<\?xml-stylesheet/i.test(raw), 'O DOCX contém instruções XML externas não permitidas.');
    const doc=new DOMParser().parseFromString(raw,'application/xml');
    valido(!doc.getElementsByTagName('parsererror').length, 'O Word não foi salvo corretamente. Salve uma nova cópia.');
    return doc;
  }
  const doc=await xml('word/document.xml',12000000);
  const w=doc.documentElement.namespaceURI;
  valido(w && /\/wordprocessingml\/(?:2006\/)?main$/.test(w));
  const rels=new Map(), cache=new Map();
  if(entries.has('word/_rels/document.xml.rels')){
    const rel=await xml('word/_rels/document.xml.rels',2000000);
    for(const x of rel.getElementsByTagNameNS('*','Relationship')) {
      const id=x.getAttribute('Id'), dest=x.getAttribute('Target')||'';
      if(!/\/image$/i.test(x.getAttribute('Type')||'')) continue;
      valido(!rels.has(id));
      const ok=!/^external$/i.test(x.getAttribute('TargetMode')||'') && /^(?:\/word\/)?media\/[^\\/:?#]+\.(png|jpe?g|webp)$/i.test(dest);
      rels.set(id,ok?(dest.startsWith('/')?dest.slice(1):'word/'+dest):null);
    }
  }
  function assinatura(b) {
    const marca=(i,s)=>Array.from(s).every((c,j)=>b[i+j]===c.charCodeAt(0));
    if(b.length>24 && b[0]===137 && marca(1,'PNG\r\n\x1a\n')) return 'png';
    if(b.length>12 && b[0]===255 && b[1]===216 && b[2]===255) return 'jpeg';
    if(b.length>20 && marca(0,'RIFF') && marca(8,'WEBP')) return 'webp';
    return '';
  }
  // Antes de pedir a decodificação ao navegador, verificar os limites dos quadros.
  function dimensoes(b,tipo) {
    const view=new DataView(b.buffer,b.byteOffset,b.byteLength);
    if(tipo==='png') return [view.getUint32(16),view.getUint32(20)];
    if(tipo==='jpeg') {
      for(let i=2;i+9<b.length;){
        if(b[i++]!==255) break;
        while(b[i]===255)i++;
        const tipoQuadro=b[i++];
        if(tipoQuadro===217 || tipoQuadro===218 || i+7>b.length) break;
        const tam=view.getUint16(i);
        if(tam<2||i+tam>b.length)break;
        if([192,193,194,195,197,198,199,201,202,203,205,206,207].includes(tipoQuadro))
          return [view.getUint16(i+5),view.getUint16(i+3)];
        i+=tam;
      }
    }
    if(tipo==='webp' && b.length>=30) {
      const sub=String.fromCharCode(...b.subarray(12,16));
      if(sub==='VP8X')return [1+view.getUint16(24,true)+b[26]*65536,1+view.getUint16(27,true)+b[29]*65536];
      if(sub==='VP8L')return [1+(view.getUint16(21,true)&16383),1+((view.getUint32(21,true)>>>14)&16383)];
      if(sub==='VP8 ')return [view.getUint16(26,true)&16383,view.getUint16(28,true)&16383];
    }
    return [0,0];
  }
  async function foto(id) {
    const caminho=rels.get(id);
    valido(caminho && entries.has(caminho), 'A figura está ausente, vinculada à internet ou em formato incompatível. Incorpore-a ao Word.');
    if(cache.has(caminho))return cache.get(caminho);
    const erro='Não foi possível ler a imagem. Use PNG, JPEG ou WebP de até 1,49 MB.';
    const entry=entries.get(caminho);
    valido(entry.size<=1490000,erro);
    const b=await abrir(caminho,1490000);
    const tipo=assinatura(b);
    valido(tipo,erro);
    const [largura,altura]=dimensoes(b,tipo);
    valido(largura>0 && altura>0 && largura*altura<=16000000,
      'A figura excede 16 megapixels ou tem dimensões inválidas. Revise o tamanho.');
    let base='';
    for(let i=0;i<b.length;i+=24576) base+=btoa(String.fromCharCode(...b.subarray(i,i+24576)));
    const src='data:image/'+tipo+';base64,'+base;
    const img=new Image();
    img.src=src;
    try {
      await img.decode();
    }catch{recusar(erro);}
    valido(img.naturalWidth>0 && img.naturalHeight>0 && img.naturalWidth*img.naturalHeight<=16000000,
      'A figura excede 16 megapixels. Reduza suas dimensões antes de importar.');
    cache.set(caminho,src);
    return src;
  }
  // Uma linha pode conter texto em vários trechos de formatação e uma ou mais imagens.
  const ps=doc.getElementsByTagNameNS(w,'p');
  valido(ps.length<=50000, 'Documento longo demais. Divida as questões em grupos menores.');
  const linhas=[];
  for(const p of ps) {
    if(p.parentElement?.closest('p,txbxContent,del,moveFrom')) continue;
    let texto='', imagens=[], erro='';
    function fechar(){
      if(texto.trim()||imagens.length||erro) linhas.push({s:texto.trim(),imagens,erro});
      texto='';imagens=[];erro='';
    }
    for(const el of p.getElementsByTagName('*')){
      const k=el.localName;
      if(el.namespaceURI===w) {
        if(k==='vanish'||k==='del'||k==='moveFrom')erro='Aceite ou rejeite as revisões e remova o texto oculto antes de importar.';
        if(k==='t') texto+=el.textContent;
        if(k==='tab') texto+=' ';
        if(k==='br'||k==='cr') fechar();
        if(k==='object'||k==='txbxContent'||k==='sym'||k==='fldSimple'||k==='instrText')erro='Há campos, símbolos ou objetos especiais. Converta-os em texto ou imagem.';
        if((k==='drawing'||k==='pict') && !el.getElementsByTagNameNS('*','blip').length && !el.getElementsByTagNameNS('*','imagedata').length) erro='Converta o desenho em uma imagem incorporada.';
      }
      if(k==='oMath'||k==='oMathPara') erro='Converta as equações do Word em texto ou imagens.';
      if(k==='blip'||k==='imagedata'){
        const atribut=Array.from(el.attributes).find(a=>a.localName===(k==='blip'?'embed':'id'));
        if(!atribut) erro='A figura está vinculada. Insira uma imagem local no Word.';
        else imagens.push(atribut.value);
      }
    }
    fechar();
  }
  const questoes=[],avisos=[];
  const chaveArquivo=entries.get('word/document.xml').crc.toString(16)+'-'+crc(bytes.subarray(inicio,fim)).toString(16);
  const marcador=s=>/^={2,}\s*(questao|fim)\s*={2,}$/.exec(limpar(s))?.[1];
  const blocos=[];
  let aberto=null;
  for(const l of linhas){
    const tipo=marcador(l.s);
    if(tipo==='questao'){
      if(aberto) blocos.push(null);
      aberto=[];
    }else if(tipo==='fim'){
      if(aberto) blocos.push(aberto);
      aberto=null;
    }else if(aberto) aberto.push(l);
  }
  if(aberto) blocos.push(null);
  valido(blocos.length && blocos.length<=1500, 'Use o modelo AfirmePlay com os marcadores === QUESTÃO === e === FIM ===. Limite de 1.500 itens por arquivo.');
  const campos=new Map([['serie','ano'],['ano','ano'],['gradeid','grade'],['disciplina','disc'],['componente','disc'],['subjectid','subject'],['habilidade','hab'],['descritor','descritor'],['referencia','referencia'],['matriz','referencia'],['foco','foco'],['dificuldade','nivel']]);
  async function questao(bloco, indice) {
    valido(bloco, 'Falta o marcador === FIM ===.');
    const meta={}, apoio=[], codImgs=[], ops=[], sol=[], exp=[];
    let modo='cab', atual;
    for(const l of bloco){
      valido(!l.erro,l.erro);
      let s=l.s;
      const campo=/^([^:]{1,28}):\s*(.*)$/u.exec(s);
      const nome=campo?limpar(campo[1]):'';
      if(modo==='cab' && campos.has(nome)){
        const chave=campos.get(nome);
        valido(!meta[chave]||meta[chave]===campo[2], 'Campo de identificação repetido. Revise os dados da questão.');
        meta[chave]=campo[2].trim();
        continue;
      }
      if(modo==='cab' && nome==='enunciado'){modo='enun';s=campo[2];}
      else if(modo==='enun' && nome==='alternativas'){modo='op';s=campo[2];}
      else if((modo==='op'||modo==='sol') && (nome==='solucao'||nome==='gabarito')){modo='sol';s=campo[2];}
      else if((modo==='op'||modo==='sol') && (nome==='explicacao'||nome==='justificativa')){modo='exp';s=campo[2];}
      if(!s&&!l.imagens.length)continue;
      if(modo==='cab'){
        valido(!l.imagens.length,'Inclua a figura depois do rótulo Enunciado.');
      }else if(modo==='enun') {
        if(s) apoio.push(s);
        codImgs.push(...l.imagens);
      }else if(modo==='op'){
        const m=/^([A-Z])\s*[).:\-–]\s*(.*)$/i.exec(s);
        if(m){
          valido(m[1].toUpperCase()===letras[ops.length],'Organize as alternativas de A a E, sem letras repetidas ou ausentes.');
          atual={partes:[],imagens:[],certa:false};
          ops.push(atual);s=m[2];
        }
        valido(atual,'Comece cada alternativa com uma letra, por exemplo A).');
        if(/\[\s*correta\s*\]/i.test(s)){
          atual.certa=true;
          s=s.replace(/\[\s*correta\s*\]/ig,'').trim();
        }
        if(s)atual.partes.push(s);
        atual.imagens.push(...l.imagens);
      }else{
        valido(!l.imagens.length, 'A solução deve ser escrita em texto.');
        (modo==='sol'?sol:exp).push(s);
      }
    }
    const buscar=(mapa,id)=>Object.keys(mapa).find(k=>mapa[k]===id?.toLowerCase());
    const anoId=buscar(ids.series,meta.grade),discId=buscar(ids.disciplinas,meta.subject);
    const num=meta.ano?/^([1-9])(?=\b|[º°ª])/.exec(meta.ano)?.[1]:anoId;
    valido(num && (!anoId||num===anoId), 'Confira a série do 1º ao 9º ano e o GradeId.');
    const nome=limpar(meta.disc||discId||'');
    const disciplina=/^(matematica|mat)$/.test(nome)?'Matemática':/^(lingua portuguesa|portugues|lp)$/.test(nome)?'Língua Portuguesa':'';
    valido(disciplina&&(!discId||disciplina.endsWith(discId)||discId==='Português'&&disciplina==='Língua Portuguesa'), 'Confira a disciplina e o SubjectId.');
    const habilidade=meta.hab||'Sem código';
    valido(habilidade.length<=160 && (meta.nivel||'').length<=100, 'Reduza o código de habilidade ou a descrição de dificuldade.');
    const enunciado=apoio.pop(),texto=apoio.join('\n');
    valido(enunciado && enunciado.length<=16000 && texto.length<=16000,'Inclua o enunciado e limite o texto e o comando a 16.000 caracteres cada.');
    valido(ops.length>=2 && ops.length<=5, 'São necessárias de duas a cinco alternativas.');
    const marcadas=ops.map((a,i)=>a.certa?letras[i]:'').filter(Boolean);
    valido(marcadas.length<=1,'Mais de uma alternativa está marcada como correta.');
    const letrasSol=sol.filter(t=>/^(?:alternativa\s*)?\(?[A-E]\)?[.:-]?$/i.test(t));
    valido(letrasSol.length<=1,'A solução contém várias letras. Deixe somente a resposta correta.');
    const letra=/^(?:(?:alternativa|letra|resposta(?: correta)?|gabarito)\s*[:\-]?\s*)?\(?([a-e])\)?(?:[.\-:–]|\s+[-–:])?(?:\s+(.+))?$/i.exec(sol[0]||'');
    const apenasLetra=letra && (!letra[2]||/[).:\-–]\s+/.test(sol[0]));
    if(sol[0] && /^(?:alternativa\s*)?[A-E]\s*(?:ou|e|[,/;])\s*[A-E]\b/i.test(sol[0]))recusar('A solução contém mais de uma resposta.');
    if(sol[0] && /^[F-Z]\)?[.]?$/i.test(sol[0]))recusar('A solução informa uma letra de alternativa inválida.');
    const solucao=apenasLetra?letra[1].toUpperCase():'';
    const gabarito=solucao||marcadas[0];
    valido(gabarito && letras.slice(0,ops.length).includes(gabarito), 'Falta um gabarito válido. Marque [CORRETA] ou informe a letra em Solução.');
    valido(!solucao||!marcadas.length||marcadas[0]===solucao,'O gabarito diverge da marca [CORRETA].');
    const explicacao=[...(apenasLetra?[letra[2]||'',...sol.slice(1)]:sol),...exp].filter(Boolean).join('\n');
    valido(explicacao.length<=12000,'Reduza a explicação para até 12.000 caracteres.');
    valido(codImgs.length<=6,'Há mais de seis imagens de apoio.');
    const imagens=[],alternativas=[],imagensAlternativas=[];
    for(const id of codImgs) imagens.push(await foto(id));
    for(const [i,op] of ops.entries()){
      valido(op.imagens.length<=1,'Use até uma imagem por alternativa.');
      const src=op.imagens.length?await foto(op.imagens[0]):'';
      const a=op.partes.join('\n')||(src?'Imagem '+letras[i]:'');
      valido(a && a.length<=6000,'Confira se há uma alternativa vazia ou com mais de 6.000 caracteres.');
      alternativas.push(a); imagensAlternativas.push(src);
    }
    const pares=new Set(alternativas.map((v,i)=>v+'\u0001'+imagensAlternativas[i]));
    valido(pares.size===alternativas.length,'Há alternativas idênticas. Confira os textos e imagens.');
    if(!imagens.length&&!imagensAlternativas.some(Boolean)){
      const pista=limpar(texto+' '+enunciado);
      valido(!/\b(?:observe|veja|analise|considere|leia) (?:a |o |as |os |esta |este )?(?:figura|imagem|foto|grafico|mapa|tirinha|ilustracao|desenho|tabela)\b|(?:figura|imagem|foto|grafico|mapa|desenho|tabela|ilustracao) (?:abaixo|a seguir|ao lado)|\b(?:no desenho|na figura|na imagem|na foto)\b/.test(pista), 'O texto parece depender de uma imagem ausente. Confira o material de apoio.');
    }
    const item={id:'word-'+chaveArquivo+'-'+indice,ano:Number(num),disciplina,habilidade,texto,enunciado,alternativas,gabarito,explicacao};
    if(meta.nivel)item.dificuldade=meta.nivel;
    for(const [nome,limite] of [['descritor',160],['referencia',100],['foco',240]]){
      if (!meta[nome]) continue;
      valido(meta[nome].length<=limite,'Reduza o campo '+nome+' para até '+limite+' caracteres.');
      item[nome]=meta[nome];
    }
    if(imagens.length)item.imagens=imagens;
    if(imagensAlternativas.some(Boolean))item.imagensAlternativas=imagensAlternativas;
    return item;
  }
  let total=0;
  for(let i=0;i<blocos.length;i++){
    let q;
    try{q=await questao(blocos[i],i+1);}
    catch(e){avisos.push('Questão '+(i+1)+'. '+(e.message||'Revise o formato.'));continue;}
    total+=cod.encode(JSON.stringify(q)).length+1;
    valido(total<=44000000,'As questões e figuras ultrapassam 44 MB para o jogo. Importe um documento menor.');
    questoes.push(q);
  }
  valido(questoes.length,'Nenhuma questão pôde ser importada. '+avisos.slice(0,2).join(' '));
  return {questoes,avisos};
}
