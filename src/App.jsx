import { useCallback, useEffect, useRef, useState } from 'react';

const CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID || '';
const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === 'true';
const DEMO_ADMIN_EMAIL = import.meta.env.VITE_DEMO_ADMIN_EMAIL || '';

function hasValidGoogleToken() {
  const token = localStorage.getItem('bulapesa_google_token');
  if (!token) return false;
  try {
    const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
    return Number(payload.exp) * 1000 > Date.now() + 30000;
  } catch { return false; }
}

function getSessionUserName() {
  const saved = localStorage.getItem('bulapesa_user_name');
  if (saved) return saved;
  try {
    const token = localStorage.getItem('bulapesa_google_token');
    const email = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).email || '';
    return email.split('@')[0] || 'your account';
  } catch { return 'your account'; }
}

function GoogleMark() {
  return <svg aria-hidden="true" viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5Z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.89c-.58 2.96-2.26 5.48-4.76 7.18l7.73 6C44.37 38.02 46.98 31.86 46.98 24.55Z"/><path fill="#FBBC05" d="M10.53 28.59a14.5 14.5 0 0 1 0-9.18l-7.98-6.2a24 24 0 0 0 0 21.57l7.98-6.19Z"/><path fill="#34A853" d="M24 48c6.48 0 11.94-2.13 15.91-5.8l-7.73-6c-2.14 1.45-4.88 2.3-8.18 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.2C6.51 42.62 14.62 48 24 48Z"/></svg>;
}

function PasswordField({ name, label, placeholder, autoComplete, minLength, showStrength = false }) {
  const [visible, setVisible] = useState(false);
  const [value, setValue] = useState('');
  const rules = [
    ['10 or more characters', value.length >= 10],
    ['Uppercase and lowercase letters', /[A-Z]/.test(value) && /[a-z]/.test(value)],
    ['At least one number', /\d/.test(value)],
    ['At least one special character', /[^A-Za-z0-9\s]/.test(value)],
    ['No spaces', value.length > 0 && !/\s/.test(value)]
  ];
  const strength = rules.filter(([, passed]) => passed).length;
  const strengthLabel = strength === 5 ? 'Strong' : strength >= 3 ? 'Getting stronger' : 'Weak';
  return <div className="password-field"><label htmlFor={`auth-${name}`}>{label}</label><span className="password-input-wrap"><input id={`auth-${name}`} name={name} type={visible ? 'text' : 'password'} value={value} onChange={event => setValue(event.target.value)} placeholder={placeholder} autoComplete={autoComplete} required minLength={minLength} maxLength={128}/><button className="password-visibility" type="button" aria-label={visible ? 'Hide password' : 'Show password'} aria-pressed={visible} title={visible ? 'Hide password' : 'Show password'} onClick={() => setVisible(current => !current)}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>{!visible && <path d="m3 3 18 18"/>}</svg></button></span>{showStrength && <div className={`password-strength strength-${strength === 5 ? 'strong' : strength >= 3 ? 'medium' : 'weak'}`}><div className="password-strength-head"><span>Password strength</span><strong>{value ? strengthLabel : 'Not set'}</strong></div><div className="password-strength-meter" aria-label={`Password strength: ${strengthLabel}`}><i style={{ width: `${strength * 20}%` }}/></div><ul>{rules.map(([rule, passed]) => <li className={passed ? 'passed' : ''} key={rule}><span aria-hidden="true">{passed ? '✓' : '○'}</span>{rule}</li>)}</ul></div>}</div>;
}

function LoginPage({ onLogin, onAuthenticated, initialNotice = '' }) {
  const buttonRef = useRef(null);
  const [message, setMessage] = useState('');
  const [messageType, setMessageType] = useState('error');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState(DEMO_MODE ? 'login' : new URLSearchParams(location.search).has('reset') ? 'reset' : 'login');
  const [email, setEmail] = useState(DEMO_MODE ? DEMO_ADMIN_EMAIL : '');

  useEffect(() => {
    if (!message || (!navigator.onLine && message.includes('network connection is unavailable'))) return undefined;
    const timer = window.setTimeout(() => setMessage(''), 4000);
    return () => window.clearTimeout(timer);
  }, [message]);

  useEffect(() => { if (initialNotice) setNotice(initialNotice); }, [initialNotice]);

  useEffect(() => {
    const updateNetworkMessage = () => {
      if (!navigator.onLine) {
        setMessageType('error');
        setMessage('Your network connection is unavailable. Check your network and try again.');
      } else {
        setMessageType('success');
        setMessage('Connection restored. You can try again.');
      }
    };
    window.addEventListener('offline', updateNetworkMessage);
    window.addEventListener('online', updateNetworkMessage);
    if (!navigator.onLine) updateNetworkMessage();
    return () => {
      window.removeEventListener('offline', updateNetworkMessage);
      window.removeEventListener('online', updateNetworkMessage);
    };
  }, []);

  useEffect(() => {
    if (DEMO_MODE || mode !== 'login' || !CLIENT_ID || !buttonRef.current) return undefined;
    let cancelled = false;
    const renderGoogle = () => {
      if (cancelled || !window.google?.accounts?.id || !buttonRef.current) return;
      window.google.accounts.id.initialize({
        client_id: CLIENT_ID,
        callback: async ({ credential }) => {
          if (!credential) return;
          setBusy(true);
          setMessage('');
          try { const user = await onLogin(credential); onAuthenticated(user); }
          catch (error) { setMessageType('error'); setMessage(error.message || 'Google sign-in could not be completed.'); setBusy(false); }
        }
      });
      window.google.accounts.id.renderButton(buttonRef.current, { theme: 'outline', size: 'large', shape: 'rectangular', text: 'continue_with', width: 360, logo_alignment: 'left' });
    };
    if (window.google?.accounts?.id) renderGoogle();
    else {
      const script = document.createElement('script');
      script.src = 'https://accounts.google.com/gsi/client';
      script.async = true;
      script.defer = true;
      script.onload = renderGoogle;
      script.onerror = () => { setMessageType('error'); setMessage('Google sign-in needs an internet connection. You can keep this page open and try again when you reconnect.'); };
      document.head.appendChild(script);
    }
    return () => { cancelled = true; };
  }, [onLogin, mode]);

  const submit = async event => {
    event.preventDefault(); setBusy(true); setMessage(''); setNotice('');
    const form = new FormData(event.currentTarget);
    const payload = Object.fromEntries(form.entries());
    try {
      if (DEMO_MODE && mode === 'register') throw new Error('Account creation is disabled in this read-only test preview. Use the test account to sign in.');
      if (DEMO_MODE && mode === 'forgot') throw new Error('Password recovery is unavailable for the temporary test account.');
      if ((mode === 'register' || mode === 'reset') && payload.password !== payload.confirm_password) throw new Error('The passwords do not match.');
      const route = { login: '/api/auth/login', register: '/api/auth/register', forgot: '/api/auth/forgot-password', reset: '/api/auth/reset-password' }[mode];
      if (mode === 'reset') payload.token = new URLSearchParams(location.search).get('reset') || '';
      delete payload.confirm_password;
      const response = await fetch(route, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || 'The request could not be completed.');
      if (mode === 'register') {
        setEmail(payload.email);
        setMode('login');
        setMessageType('success');
        setMessage('Account registered successfully. Sign in to continue.');
      } else if (mode === 'login') {
        localStorage.setItem('bulapesa_google_token', result.token);
        onAuthenticated(result.user);
      }
      else if (mode === 'forgot') setNotice(result.message || 'If an account exists, a reset link will be sent shortly.');
      else { setNotice(result.message || 'Password updated. You can sign in now.'); setMode('login'); history.replaceState({}, '', location.pathname); }
    } catch (error) {
      setMessageType('error');
      setMessage(!navigator.onLine || error instanceof TypeError
        ? 'Your network connection is unavailable. Check your network and try again.'
        : error.message || 'Could not connect to the server. Please try again.');
    }
    finally { setBusy(false); }
  };
  const title = { login: 'Sign in to your workspace', register: 'Create your account', forgot: 'Reset your password', reset: 'Choose a new password' }[mode];

  return <main className="login-page">
    <section className="login-story">
      <div className="login-story-inner">
        <div className="login-brand"><img src="/images/BulapesaLogo.jpeg" alt="Bulapesa Medical Centre"/><div><strong>BULAPESA</strong><span>MEDICAL CENTRE LTD.</span></div></div>
        <div className="login-message"><span className="login-eyebrow"><i/> CARE • TRUST • WELLNESS</span><h1>Your health is<br/><em>our inspiration.</em></h1><p>A calmer way to manage your clinic and pharmacy, all in one secure workspace.</p><div className="login-points"><div><span>✓</span><div><strong>Clinic at a glance</strong><small>Appointments, customers and daily activity together.</small></div></div><div><span>✓</span><div><strong>Pharmacy made simple</strong><small>Keep medicine stock and sales organized.</small></div></div></div></div>
        <div className="login-story-footer"><span className="online-indicator"/><span>{navigator.onLine ? 'Workspace ready when you are' : 'Sign-in page available offline'}</span></div>
      </div>
      <div className="login-decoration login-decoration-one"/><div className="login-decoration login-decoration-two"/>
    </section>
    <section className="login-panel"><div className="login-card"><div className="login-mobile-brand"><img src="/images/BulapesaLogo.jpeg" alt="Bulapesa Medical Centre"/></div><h2>{title}</h2><p className="login-subtitle">{mode === 'login' && DEMO_MODE ? 'Sign in to preview the Bulapesa workspace.' : mode === 'login' ? 'Enter your email and password to continue.' : mode === 'register' ? 'Set up your workspace account.' : mode === 'forgot' ? 'Enter your email and we will send a reset link if an account exists.' : 'Enter and confirm your new password.'}</p>{DEMO_MODE && <div className="demo-login-note">Testing preview · read-only · changes are not saved.</div>}
      <form className="auth-form" onSubmit={submit}>
        {mode === 'register' && <label>Full name<input name="full_name" type="text" placeholder="Enter your full name" autoComplete="name" required minLength="2" maxLength="120"/></label>}
        {(mode !== 'reset') && <label>Email address<input name="email" type="email" placeholder="you@example.com" value={email} autoComplete="email" autoCapitalize="none" spellCheck="false" onChange={event => setEmail(event.target.value.toLowerCase())} required/></label>}
        {(mode === 'login' || mode === 'register') && <PasswordField name="password" label="Password" placeholder={mode === 'login' ? 'Enter your password' : 'Create a strong password'} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} minLength={mode === 'register' ? 10 : undefined} showStrength={mode === 'register'}/>}
        {mode === 'reset' && <PasswordField name="password" label="New password" placeholder="Create a strong password" autoComplete="new-password" minLength="10" showStrength/>}
        {(mode === 'register' || mode === 'reset') && <PasswordField name="confirm_password" label="Confirm password" placeholder="Re-enter your password" autoComplete="new-password" minLength="10"/>}
        <button className="auth-submit" type="submit" disabled={busy}>{busy ? 'Please wait…' : ({ login: 'Sign in', register: 'Create account', forgot: 'Send reset link', reset: 'Update password' }[mode])}</button>
      </form>
      {mode === 'login' && <><div className="login-divider"><span>OR</span></div>{CLIENT_ID && !DEMO_MODE ? <div className={`google-login ${busy?'is-busy':''}`} ref={buttonRef}/> : <button className="google-login-fallback" onClick={()=>{setMessageType('error');setMessage(DEMO_MODE ? 'Google sign-in is not enabled for this test preview. Please use the test account.' : 'Google sign-in is currently unavailable. Please use email and password.');}}><GoogleMark/><span>Continue with Google</span></button>}</>}
      {busy && mode === 'login' && <div className="login-busy"><i/> Signing in…</div>}
      {notice && <div className="auth-notice" role="status">{notice}</div>}
      <div className="auth-links">{mode === 'login' && <><button type="button" onClick={()=>{setMode('forgot');setMessage('');setNotice('');}}>Forgot password?</button><span>New here? <button type="button" onClick={()=>{setMode('register');setMessage('');setNotice('');}}>Create an account</button></span></>}{mode !== 'login' && <button type="button" onClick={()=>{setMode('login');setMessage('');setNotice('');}}>Back to sign in</button>}</div>
      {message && <div className={`login-toast ${messageType === 'success' ? 'is-success' : ''}`} role={messageType === 'success' ? 'status' : 'alert'}>{message}</div>}
    </div><footer className="login-panel-footer">© {new Date().getFullYear()} Bulapesa Medical Centre Ltd.</footer></section>
  </main>;
}

function Workspace({ onSignOut, username }) {
  const [confirmLogout, setConfirmLogout] = useState(false);
  useEffect(() => {
    const legacy = document.createElement('script');
    legacy.type = 'module';
    legacy.src = '/app.js';
    document.body.appendChild(legacy);
    return () => legacy.remove();
  }, []);
  useEffect(() => {
    if (!confirmLogout) return undefined;
    const closeOnEscape = event => { if (event.key === 'Escape') setConfirmLogout(false); };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [confirmLogout]);

  return <div className="app-shell">
    <aside className="sidebar" id="sidebar">
      <div className="brand-header"><div className="brand"><img className="brand-logo" src="/images/BulapesaLogo.jpeg" alt="Bulapesa Medical Centre logo"/><div><strong>BULAPESA</strong><small>MEDICAL CENTRE LTD.</small></div></div><button className="sidebar-toggle" id="sidebar-toggle" type="button" aria-label="Compact side menu" aria-expanded="true" aria-controls="navigation" title="Compact side menu">‹</button></div>
      <div className="workspace-label">MEDICAL CENTRE</div>
      <nav id="navigation" aria-label="Main navigation">
        <button className="nav-link active" data-page="dashboard" title="Overview" aria-label="Overview"><span>▦</span><span className="nav-label">Overview</span></button><button className="nav-link" data-page="sales" title="Sales history" aria-label="Sales history"><span>▤</span><span className="nav-label">Sales history</span></button><button className="nav-link" data-page="medicines" title="Medicines &amp; stock" aria-label="Medicines and stock"><span>▣</span><span className="nav-label">Medicines &amp; stock</span></button><button className="nav-link" data-page="customers" title="Customers" aria-label="Customers"><span>♙</span><span className="nav-label">Customers</span></button><button className="nav-link" data-page="appointments" title="Appointments" aria-label="Appointments"><span>◷</span><span className="nav-label">Appointments</span></button>
      </nav>
      <div className="sidebar-bottom"><div className="signed-in"><div className="avatar">⚙</div><div><button className="settings-name" type="button" data-page="settings" title="Settings">Settings</button><small>Pharmacy workspace</small></div></div><button className="nav-link sidebar-logout" type="button" onClick={()=>setConfirmLogout(true)} title="Log out" aria-label="Log out"><span>↪</span><span className="nav-label">Log out</span></button></div>
    </aside>
    <main className="main-area"><header className="topbar"><button className="mobile-menu" id="mobile-menu" aria-label="Toggle navigation">☰</button><div className="crumb"><span>BULAPESA</span><b>/</b><strong id="page-label">Overview</strong></div><div className="topbar-right"><span className="live-dot"/><span>{DEMO_MODE ? 'Test preview · read-only' : 'Local workspace'}</span><div className="avatar small">{(username || 'U').charAt(0).toUpperCase()}</div></div></header><section className="page" id="page-content" aria-live="polite"><div className="loading">Loading workspace…</div></section></main>
    <div id="overlay-root"/><div className="toast" id="toast" role="status"/>
    {confirmLogout && <div className="logout-confirm-backdrop" onMouseDown={event=>{if(event.target===event.currentTarget)setConfirmLogout(false);}}><section className="logout-confirm" role="alertdialog" aria-modal="true" aria-labelledby="logout-title" aria-describedby="logout-description"><span className="logout-confirm-icon" aria-hidden="true">↪</span><h2 id="logout-title">Log out of Bulapesa?</h2><p id="logout-description">Are you sure you want to log out, <strong>{username}</strong>? You can cancel to stay in your workspace.</p><div className="logout-confirm-actions"><button type="button" className="logout-cancel" onClick={()=>setConfirmLogout(false)}>Cancel</button><button type="button" className="logout-accept" onClick={onSignOut}>Log out</button></div></section></div>}
  </div>;
}

function WorkspaceLoading({ username }) {
  return <main className="workspace-connect" role="status" aria-live="polite">
    <div className="workspace-connect-glow"/>
    <section className="workspace-connect-card">
      <img className="workspace-connect-logo" src="/images/BulapesaLogo.jpeg" alt="Bulapesa Medical Centre"/>
      <div className="workspace-connect-spinner" aria-hidden="true"><i/></div>
      <span className="workspace-connect-kicker"><i/> SECURE WORKSPACE</span>
      <h1>Connecting {username} to your workspace</h1>
      <p>Preparing your clinic workspace. This will only take a moment.</p>
      <div className="workspace-connect-track" aria-hidden="true"><span/></div>
      <small>Please wait a moment</small>
    </section>
  </main>;
}

export default function App() {
  const [authenticated, setAuthenticated] = useState(hasValidGoogleToken);
  const [connectingName, setConnectingName] = useState(() => hasValidGoogleToken() ? getSessionUserName() : '');
  const [username, setUsername] = useState(getSessionUserName);
  const [emailChangeNotice, setEmailChangeNotice] = useState('');
  const handleLogin = useCallback(async credential => {
    const response = await fetch('/api/auth/google', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ credential }) });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || 'Google sign-in was rejected.');
    localStorage.setItem('bulapesa_google_token', result.token);
    return { full_name: result.name || result.email };
  }, []);
  const beginConnecting = useCallback(user => {
    const name = user?.full_name || user?.name || user?.email || 'your account';
    setUsername(name);
    localStorage.setItem('bulapesa_user_name', name);
    localStorage.setItem('bulapesa-sidebar-collapsed', 'true');
    setConnectingName(name);
    window.setTimeout(() => {
      setAuthenticated(true);
      setConnectingName('');
    }, 1800);
  }, []);
  useEffect(() => {
    const expireSession = () => setAuthenticated(false);
    window.addEventListener('bulapesa-session-expired', expireSession);
    return () => window.removeEventListener('bulapesa-session-expired', expireSession);
  }, []);
  useEffect(() => {
    const token = new URLSearchParams(location.search).get('confirm_email_change');
    if (!token) return;
    history.replaceState({}, '', location.pathname);
    fetch('/api/auth/confirm-email-change', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token }) })
      .then(async response => { const result = await response.json().catch(() => ({})); if (!response.ok) throw new Error(result.error || 'This email change link could not be confirmed.'); return result; })
      .then(result => { localStorage.removeItem('bulapesa_google_token'); localStorage.removeItem('bulapesa_user_name'); setAuthenticated(false); setEmailChangeNotice(result.message); })
      .catch(error => setEmailChangeNotice(error.message));
  }, []);
  const handleSignOut = () => { localStorage.removeItem('bulapesa_google_token'); localStorage.removeItem('bulapesa_user_name'); localStorage.setItem('bulapesa-sidebar-collapsed', 'true'); window.location.reload(); };
  if (connectingName) return <WorkspaceLoading username={connectingName}/>;
  return authenticated ? <Workspace onSignOut={handleSignOut} username={username}/> : <LoginPage onLogin={handleLogin} onAuthenticated={beginConnecting} initialNotice={emailChangeNotice}/>;
}
