from pathlib import Path
import re

BASE = Path(__file__).resolve().parent
MD = BASE / '01_Manuscript_EN_v0.9_revision_20261128.md'
if not MD.exists():
    MD = BASE / '01_Manuscript_EN_v0.7_20261126.md'
if not MD.exists():
    MD = BASE.parent / '01_Manuscript_EN_v0.7_20261126.md'
lines = MD.read_text(encoding='utf-8').splitlines()
title = lines[0][2:]
abstract = MD.read_text(encoding='utf-8').split('## Abstract\n\n', 1)[1].split('\n\n**Keywords:**', 1)[0]
keywords = re.search(r'^\*\*Keywords:\*\* (.*)$', MD.read_text(encoding='utf-8'), re.M).group(1)

def esc(s):
    s = s.replace('\\', r'\textbackslash{}')
    for old, new in [('&',r'\&'),('%',r'\%'),('#',r'\#'),('_',r'\_'),('$',r'\$'),('{',r'\{'),('}',r'\}')]:
        s = s.replace(old,new)
    for old, new in [('–','--'),('—','---'),('−','-'),('×',r'$\times$'),('≠',r'$\neq$'),('≤',r'$\leq$'),('≥',r'$\geq$'),('∈',r'$\in$'),('⊆',r'$\subseteq$'),('Σ',r'$\Sigma$'),('Δ',r'$\Delta$'),('∅',r'$\emptyset$'),('°',r'$^\circ$')]:
        s=s.replace(old,new)
    return s

def inline(s):
    s=s.replace('`0.388.0+7f8e9ee121c4dcb718f857a501d26170faea4f2e`', '`0.388.0+7f8e9ee` (full build hash in artifact)')
    s=s.replace('`raw_archives/Reproducibility_Code_and_Inputs_20261126/README_Reproduction.md`', '`README_Reproduction.md`')
    math=[]
    s=re.sub(r'(?<!\\)\$(.+?)(?<!\\)\$',lambda m:(math.append(m.group(0)) or f'ZXMATH{len(math)-1}ZX'),s)
    s=esc(s)
    s=re.sub(r'`([^`]+)`',lambda m: r'\path{'+m.group(1).replace(r'\_','_')+'}',s)
    s=s.replace('interface/persistence/batching', 'interface, persistence, and batching')
    s=re.sub(r'\*\*(.+?)\*\*',r'\\textbf{\1}',s)
    s=re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)',r'\\emph{\1}',s)
    def cite(m):
        raw=m.group(1)
        ids=[]
        for token in re.split(r'[, ]+',raw):
            if not token: continue
            pair=re.fullmatch(r'(\d+)--(\d+)',token)
            if pair: ids += list(range(int(pair.group(1)),int(pair.group(2))+1))
            elif token.isdigit(): ids.append(int(token))
        return r'\cite{'+','.join('r'+str(x) for x in ids)+'}' if ids else m.group(0)
    s=re.sub(r'\[([0-9,\- ]+)\]',cite,s)
    def table_ref(m):
        v=m.group(1)
        roman={1:'i',2:'ii',3:'iii',4:'iv',5:'v',6:'vi',7:'vii',8:'viii'}
        lab=roman[int(v)] if v.isdigit() else v.lower()
        return r'Table~\ref{tab:'+lab+'}'
    s=re.sub(r'\bTable ([0-9]+|[IVX]+)\b',table_ref,s)
    for j,value in enumerate(math):
        s=s.replace(f'ZXMATH{j}ZX',value)
    return s

def caption(s):
    s=s.replace('**','')
    return re.sub(r'^Table (?:[0-9]+|[IVX]+)\.\s*','',s)

out=[r'\documentclass[sigconf, nonacm]{acmart}',
     r'%%% do not modify the following VLDB block %%',r'\usepackage{pvldb}',r'%%% VLDB block end %%%',
     r'\usepackage{microtype}',r'\usepackage{graphicx}',r'\usepackage{booktabs}',
     r'\setlength{\emergencystretch}{3em}',
     r'\renewcommand\vldbdoi{XX.XX/XXX.XX}',r'\renewcommand\vldbpages{XXX-XXX}',r'\renewcommand\vldbavailabilityurl{}',
     r'\begin{document}',r'\title{'+esc(title)+'}',
     r'\author{Hangyu Du}',r'\affiliation{\institution{The Hong Kong University of Science and Technology (Guangzhou)}\city{Guangzhou}\country{China}}',r'\email{dominohydu@hkust-gz.edu.cn}',
     r'\author{Si Qiao}',r'\correspondingauthor',r'\affiliation{\institution{The Hong Kong University of Science and Technology (Guangzhou)}\city{Guangzhou}\country{China}}',r'\email{siqiao@hkust-gz.edu.cn}',
     r'\renewcommand{\shortauthors}{Hangyu Du and Si Qiao}',r'\begin{abstract}',inline(abstract),r'\end{abstract}',
     r'\keywords{'+inline(keywords)+'}',r'\maketitle',r'%%% do not modify the following VLDB block %%',r'\vldbtopmatter',r'%%% VLDB block end %%%']

body=lines[lines.index('## 1. Introduction'):]
i=0; pending_caption=None; para=[]; skipping_refs=False; in_list=False
def flush():
    if para:
        out.append(inline(' '.join(x.strip() for x in para))+'\n')
        para.clear()

while i < len(body):
    line=body[i]
    if line.startswith('## References'):
        flush();skipping_refs=True;i+=1;continue
    if skipping_refs:
        if line.startswith('## Appendix A'):
            skipping_refs=False
        else:
            i+=1;continue
    if line.startswith('## Appendix A'):
        flush();out.append(r'\appendix\section{Reproduction artifact structure}');i+=1;continue
    if line.startswith('## '):
        flush();h=re.sub(r'^## \d+\.\s*','',line)
        out.append(r'\section{'+inline(h)+'}' if re.match(r'^## \d',line) else r'\section*{'+inline(h[3:])+'}')
        i+=1;continue
    if line.startswith('### '):
        flush();h=re.sub(r'^### \d+\.\d+\s*','',line)
        out.append(r'\subsection{'+inline(h)+'}');i+=1;continue
    if line.startswith('#### '):
        flush();h=re.sub(r'^#### \d+\.\d+\.\d+\s*','',line)
        out.append(r'\subsubsection{'+inline(h)+'}');i+=1;continue
    if line.startswith('**Table '):
        flush();pending_caption=caption(line);i+=1;continue
    if line.startswith('|'):
        flush();rows=[]
        while i<len(body) and body[i].startswith('|'):
            row=[x.strip() for x in body[i].strip().strip('|').split('|')]
            if not all(re.fullmatch(r':?-{3,}:?',x) for x in row): rows.append(row)
            i+=1
        cap=pending_caption or 'Results';pending_caption=None
        m=re.search(r'Table ([IVX]+)',body[i-len(rows)-1] if i-len(rows)-1>=0 else '')
        # Source table captions are ordered I through VIII.
        num=sum(1 for x in out if x.startswith('\\begin{table'))+1
        roman=['i','ii','iii','iv','v','vi','vii','viii','ix','x','xi','xii'][num-1]
        wide=len(rows[0])>=5 or num==1
        env='table*' if wide else 'table'
        out += [r'\begin{'+env+(r'}[!t]' if num==8 else r'}[t]'),r'\caption{'+inline(cap)+'}',r'\label{tab:'+roman+'}',r'\centering',r'\scriptsize',r'\setlength{\tabcolsep}{3pt}',r'\resizebox{\textwidth}{!}{%' if wide else r'\resizebox{\columnwidth}{!}{%',r'\begin{tabular}{'+'l'*len(rows[0])+'}',r'\toprule']
        for ri,row in enumerate(rows):
            out.append(' & '.join(inline(x) for x in row)+r' \\')
            if ri==0:out.append(r'\midrule')
        out += [r'\bottomrule',r'\end{tabular}}',r'\end{'+env+'}']
        continue
    if line.startswith('!['):
        flush()
        is_figure2='Figure 2' in line
        figfile='figures/semantics_updates.pdf' if is_figure2 else 'figures/architecture.pdf'
        figlabel='fig:semantics' if is_figure2 else 'fig:architecture'
        figdesc='Three-state coverage example and comparison of B1 member rescans with C reverse-membership delta propagation.' if is_figure2 else 'EvidenceStream workflow from versioned input events to complete query snapshots.'
        out += [r'\begin{figure*}[t]',r'\centering',r'\includegraphics[width=\textwidth]{'+figfile+'}',r'\Description{'+figdesc+'}']
        i+=1
        while i<len(body) and not body[i].strip():i+=1
        if i<len(body) and body[i].startswith('**Figure '):
            out.append(r'\caption{'+inline(re.sub(r'^\*\*Figure [12]\.\*\*','',body[i]).strip())+'}')
            i+=1
        out += [r'\label{'+figlabel+'}',r'\end{figure*}'];continue
    if line.startswith('```'):
        flush();code=[];i+=1
        while i<len(body) and not body[i].startswith('```'):
            code.append(body[i].replace('Δ','Delta ').replace('−','-').replace('·','*').replace('∈','in'));i+=1
        algorithm=[
            r'Input: event e; current entity and quality state; pair state; reverse membership;',
            r'       query accumulators and durable input log.',
            r'Output: admission result and complete five-field query snapshots.',
            r'Validate, deduplicate, and commit e to the durable input log.',
            r'If conflict, reject; if replay or obsolete, return the current snapshot.',
            r'T := affected pair(s) of e (old and new pair for relocation).',
            r'For each k in T: save old[k] := gated contribution g(k).',
            r'Apply upsert, retract, relocation, or declaration to pair state.',
            r'For each k in T:',
            r'    Compute $g_{\text{new}}(k)$ from the updated pair state.',
            r'    delta := $g_{\text{new}}(k)$ - $g_{\text{old}}(k)$.',
            r'    For each q in $\text{Rev}(k)$: accum[q] := accum[q] + delta.',
            r'Return all query snapshots; derive $R_q$ from fixed $D_q$.'
        ]
        out += [r'\begin{figure*}[t]',r'\hrule\vspace{3pt}',
                r'\noindent\textbf{Algorithm 1.} Cell-state delta application.\\',
                r'\small\begin{tabular}{@{}l@{}}',
                *[inline(x)+r'\\' for x in algorithm],r'\end{tabular}',
                r'\vspace{-3pt}\hrule',r'\end{figure*}'];i+=1;continue
    if line=='\\[':
        flush();eq=[];i+=1
        while i<len(body) and body[i]!='\\]':eq.append(body[i]);i+=1
        if any(r'\left(N_q,S_q,C_q,D_q,R_q\right)' in x for x in eq):
            out += [r'\begin{equation}',r'\begin{aligned}',
                    r'(N_q,S_q,C_q,D_q,R_q) &= \bigl(',
                    r'\sum_{k\in U_q}v(k)n(k),\\',
                    r'&\sum_{k\in U_q}v(k)s(k),',
                    r'\sum_{k\in U_q}v(k),\\',
                    r'&|U_q|,C_q/D_q\bigr).',
                    r'\end{aligned}',r'\end{equation}']
        else:
            out += [r'\begin{equation}',*eq,r'\end{equation}']
        i+=1
        while i<len(body) and not body[i].strip():i+=1
        if i<len(body) and re.fullmatch(r'\([1-4]\)',body[i]):i+=1
        continue
    if line.startswith('- '):
        flush()
        if not in_list:
            out.append(r'\begin{itemize}')
            in_list=True
        out.append(r'\item '+inline(line[2:]));i+=1;continue
    if not line.strip():
        flush()
        if in_list:
            out.append(r'\end{itemize}')
            in_list=False
        i+=1;continue
    para.append(line);i+=1
flush()
# Keep the wide cost-alignment table with the results it supports.  This also
# prevents a full-width appendix float from becoming a nearly empty last page.
wide_label=next((j for j,x in enumerate(out) if x==r'\label{tab:viii}'),None)
if wide_label is not None:
    wide_start=max(j for j in range(wide_label+1) if out[j] in (r'\begin{table*}[t]',r'\begin{table*}[!t]'))
    wide_end=next(j for j in range(wide_label,len(out)) if out[j]==r'\end{table*}')
    wide_block=out[wide_start:wide_end+1]
    del out[wide_start:wide_end+1]
    result_end=next(j for j,x in enumerate(out) if x==r'\section{Conclusion}')
    out[result_end:result_end]=wide_block
out.append(r'\bibliographystyle{ACM-Reference-Format}')
out.append(r'\bibliography{references}')
out.append(r'\end{document}')
(BASE/'main.tex').write_text('\n'.join(out)+'\n',encoding='utf-8')
print(BASE/'main.tex')

