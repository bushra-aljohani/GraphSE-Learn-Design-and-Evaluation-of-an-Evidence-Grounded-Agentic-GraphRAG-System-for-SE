import React,{useEffect,useId,useState} from "react";
import mermaid from "mermaid";

const ARABIC=/[\u0600-\u06ff]/;
const direction=text=>ARABIC.test(text||"")?"rtl":"auto";

function Inline({text}){
  const clean=String(text||"").replace(/\\([*_`])/g,"$1").replace(/\s*\[(?:\d+(?:\s*,\s*\d+)*)\]/g,"");
  const parts=clean.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).filter(Boolean);
  return parts.map((part,index)=>part.startsWith("`")?<code key={index} dir="ltr">{part.slice(1,-1)}</code>:part.startsWith("**")?<strong key={index}>{part.slice(2,-2)}</strong>:<React.Fragment key={index}>{part}</React.Fragment>);
}

export function Markdown({text}){
  const blocks=[];const source=String(text||"");const fence=/```([^\n]*)\n([\s\S]*?)```/g;let cursor=0,match;
  while((match=fence.exec(source))){if(match.index>cursor)blocks.push({type:"prose",value:source.slice(cursor,match.index)});blocks.push({type:"code",language:match[1].trim(),value:match[2]});cursor=fence.lastIndex;}
  if(cursor<source.length)blocks.push({type:"prose",value:source.slice(cursor)});
  return <div className="s6-rich">{blocks.map((block,index)=>{
    if(block.type==="code")return <pre key={index} dir="ltr"><code>{block.value}</code></pre>;
    const groups=block.value.trim().split(/\n\s*\n/).filter(Boolean);
    return groups.map((group,groupIndex)=>{
      const lines=group.split("\n");
      if(/^\s*#{1,6}\s+/.test(lines[0])){
        const marker=lines[0].match(/^\s*(#{1,6})\s+/)[1];
        const value=lines[0].replace(/^\s*#{1,6}\s+/,"");
        const Heading=`h${Math.min(marker.length+2,6)}`;
        const rest=lines.slice(1).filter(line=>line.trim());
        return <div key={`${index}-${groupIndex}`}><Heading dir={direction(value)}><Inline text={value}/></Heading>{rest.length>0&&(rest.every(line=>/^\s*[-*]\s+/.test(line))?<ul dir={direction(rest.join(" "))}>{rest.map((line,i)=><li key={i}><Inline text={line.replace(/^\s*[-*]\s+/,"")}/></li>)}</ul>:rest.map((line,i)=><p key={i} dir={direction(line)}><Inline text={line}/></p>))}</div>;
      }
      if(lines.every(line=>/^\s*[-*]\s+/.test(line)))return <ul key={`${index}-${groupIndex}`} dir={direction(group)}>{lines.map((line,i)=><li key={i}><Inline text={line.replace(/^\s*[-*]\s+/,"")}/></li>)}</ul>;
      if(lines.every(line=>/^\s*\d+[.)]\s+/.test(line)))return <ol key={`${index}-${groupIndex}`} dir={direction(group)}>{lines.map((line,i)=><li key={i}><Inline text={line.replace(/^\s*\d+[.)]\s+/,"")}/></li>)}</ol>;
      return <p key={`${index}-${groupIndex}`} dir={direction(group)}><Inline text={lines.join("\n")}/></p>;
    });
  })}</div>;
}

function MermaidDiagram({content}){
  const reactId=useId().replace(/:/g,"");const [svg,setSvg]=useState(""),[error,setError]=useState("");
  useEffect(()=>{let active=true;mermaid.initialize({startOnLoad:false,securityLevel:"strict",theme:"default"});
    (async()=>{try{await mermaid.parse(content);const rendered=await mermaid.render(`s6diagram${reactId}`,content);if(active){setSvg(rendered.svg);setError("")}}catch(e){if(active){setSvg("");setError(e?.message||"Diagram syntax could not be rendered.")}}})();
    return()=>{active=false};},[content,reactId]);
  if(error)return <div className="s6-diagram-error" role="alert"><b>Diagram could not be rendered</b><p>{error}</p><pre dir="ltr"><code>{content}</code></pre></div>;
  return <div className="s6-diagram" role="img" aria-label="Generated teaching diagram" dangerouslySetInnerHTML={{__html:svg}}/>;
}

function MarkdownTable({content}){
  const lines=String(content||"").split("\n").map(x=>x.trim()).filter(Boolean);const cells=line=>line.replace(/^\||\|$/g,"").split("|").map(x=>x.trim());
  if(lines.length<2)return <div className="s6-diagram-error" role="alert">Table could not be rendered.</div>;
  const heads=cells(lines[0]),rows=lines.slice(2).map(cells);
  return <div className="s6-table-wrap"><table><thead><tr>{heads.map((x,i)=><th key={i}><Inline text={x}/></th>)}</tr></thead><tbody>{rows.map((row,i)=><tr key={i}>{row.map((x,j)=><td key={j}><Inline text={x}/></td>)}</tr>)}</tbody></table></div>;
}

export function AssetContent({asset}){
  if(asset.type==="mermaid")return <MermaidDiagram content={asset.content}/>;
  if(asset.type==="table")return <MarkdownTable content={asset.content}/>;
  if(asset.type==="scenario"||asset.type==="artifact")return <div className="s6-scenario" dir={direction(asset.content)}><Markdown text={String(asset.content||"").replace(/\n\s*\n(?=\s*\d+[.)]\s+)/g,"\n")}/></div>;
  return <pre dir="ltr"><code>{asset.content}</code></pre>;
}

function Walkthrough({presentation}){
  return <div className="s6-walkthrough">{(presentation.sections||[]).map((section,index)=><details key={index} open={index===0}>
    <summary>{section.title||`Section ${index+1}`} <small>{section.steps?.length||0} lines</small></summary>
    <div className="s6-walkthrough-steps">{(section.steps||[]).map(step=><div className="s6-walkthrough-step" key={step.line_number}>
      <div className="s6-line"><b>Line {step.line_number}</b><code dir="ltr">{step.code}</code></div>
      <div className="s6-line-explanation" dir={direction(step.explanation)}><Markdown text={step.explanation}/></div>
    </div>)}</div>
  </details>)}</div>;
}

function Comparison({presentation}){
  return <div className="s6-comparison">{(presentation.sections||[]).map((section,index)=><section key={index}><h3>{section.title}</h3><Markdown text={section.body}/></section>)}</div>;
}

export default function RichTutorContent({message}){
  const presentation=message.presentation||{};
  if(presentation.kind==="walkthrough"&&presentation.sections?.length)return <Walkthrough presentation={presentation}/>;
  if(presentation.kind==="comparison"&&presentation.sections?.length)return <Comparison presentation={presentation}/>;
  return <Markdown text={message.text}/>;
}
