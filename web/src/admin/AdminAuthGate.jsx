import React, { useCallback, useEffect, useRef, useState } from "react";
import { fetchAdminAuthConfig, fetchAdminWhoAmI, loginAdminWithCode, loginAdminWithGoogle, logoutAdmin } from "./api.js";

const GOOGLE_SCRIPT_ID = "graphse-google-identity";

function loadGoogleIdentity() {
  if (window.google?.accounts?.id) return Promise.resolve(window.google);
  return new Promise((resolve, reject) => {
    const existing = document.getElementById(GOOGLE_SCRIPT_ID);
    if (existing) {
      existing.addEventListener("load", () => resolve(window.google), {once:true});
      existing.addEventListener("error", () => reject(new Error("Google Sign-In could not be loaded.")), {once:true});
      return;
    }
    const script = document.createElement("script");
    script.id = GOOGLE_SCRIPT_ID;
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.defer = true;
    script.onload = () => resolve(window.google);
    script.onerror = () => reject(new Error("Google Sign-In could not be loaded."));
    document.head.appendChild(script);
  });
}

export default function AdminAuthGate({children}) {
  const [status,setStatus]=useState("loading");
  const [config,setConfig]=useState(null);
  const [email,setEmail]=useState("");
  const [error,setError]=useState("");
  const [code,setCode]=useState("");
  const buttonRef=useRef(null);

  const checkSession=useCallback(async()=>{
    setError("");
    try {
      const current=await fetchAdminWhoAmI();
      setEmail(current.email);setStatus("authenticated");
    } catch (requestError) {
      if(requestError.status===401){setEmail("");setStatus("signed-out");return;}
      setError(requestError.message);setStatus("error");
    }
  },[]);

  useEffect(()=>{
    let active=true;
    fetchAdminAuthConfig().then((value)=>{if(active)setConfig(value);}).catch((requestError)=>{if(active){setError(requestError.message);setStatus("error");}});
    checkSession();
    return()=>{active=false;};
  },[checkSession]);

  useEffect(()=>{
    if(status!=="signed-out"||!config?.google_enabled||!buttonRef.current)return;
    let active=true;
    loadGoogleIdentity().then((google)=>{
      if(!active||!buttonRef.current)return;
      google.accounts.id.initialize({
        client_id:config.google_client_id,
        auto_select:false,
        callback:async({credential})=>{
          try{const result=await loginAdminWithGoogle(credential);setEmail(result.email);setStatus("authenticated");setError("");}
          catch(requestError){setError(requestError.message);}
        },
      });
      buttonRef.current.replaceChildren();
      google.accounts.id.renderButton(buttonRef.current,{theme:"outline",size:"large",text:"signin_with",shape:"rectangular"});
    }).catch((loadError)=>setError(loadError.message));
    return()=>{active=false;};
  },[status,config]);

  async function signOut(){
    try{await logoutAdmin();}finally{setEmail("");setStatus("signed-out");}
  }

  async function codeSignIn(event){
    event.preventDefault();setError("");
    try{const result=await loginAdminWithCode(code);setEmail(result.email);setStatus("authenticated");setCode("");}
    catch(requestError){setError(requestError.message);}
  }

  if(status==="authenticated")return children({email,signOut});
  return <main className="admin-auth-page">
    <section className="admin-auth-card" aria-live="polite">
      <div className="admin-brand-mark">G</div>
      <p className="admin-auth-kicker">GraphSE-Learn administration</p>
      <h1>{status==="loading"?"Checking access…":"Admin sign in"}</h1>
      <p>Enter the private administrator code to access participant records and validation studies.</p>
      {status==="signed-out"&&config?.code_enabled&&<form className="admin-code-form" onSubmit={codeSignIn}>
        <label htmlFor="admin-access-code">Admin access code</label>
        <input id="admin-access-code" value={code} onChange={(event)=>setCode(event.target.value)} autoComplete="current-password" required />
        <button className="primary" type="submit">Sign in</button>
      </form>}
      {status==="signed-out"&&config?.google_enabled&&<><div className="admin-auth-divider">or</div><div ref={buttonRef} className="admin-google-button"/></>}
      {status==="signed-out"&&config&&!config.enabled&&<div className="error-banner">No administrator credential has been issued. Run <code>python scripts/issue_admin_code.py</code> locally.</div>}
      {error&&<div className="error-banner" role="alert">{error}</div>}
      {status==="error"&&<button className="ghost" onClick={()=>{setStatus("loading");checkSession();}}>Retry</button>}
    </section>
  </main>;
}
