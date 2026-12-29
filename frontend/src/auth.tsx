import { useEffect, useState, type ReactNode } from "react";

export type AuthUser = {
  id: string; email: string; name: string; role: "admin" | "member";
  active: boolean; must_change_password: boolean; projects: string[];
};

type AuthState = { enabled: boolean; user: AuthUser | null; logout: () => Promise<void> };
type Props = { children: (state: AuthState) => ReactNode };

async function request(path: string, body?: unknown, method = "POST") {
  const response = await fetch(path, { method, credentials: "same-origin", cache: "no-store",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body) });
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof value.detail === "string" ? value.detail : `Request failed (${response.status})`);
  return value;
}

export function AuthBoundary({ children }: Props) {
  const [enabled, setEnabled] = useState(false);
  const [ready, setReady] = useState(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    void request("/api/auth/status", undefined, "GET").then(async (status) => {
      if (!active) return;
      setEnabled(Boolean(status.enabled));
      if (status.enabled) {
        try { setUser(await request("/api/auth/me", undefined, "GET") as AuthUser); }
        catch { setUser(null); }
      }
    }).catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : "Could not reach the server"); })
      .finally(() => { if (active) setReady(true); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!enabled || !user) return;
    const timer = window.setInterval(() => {
      void request("/api/auth/me", undefined, "GET").then((fresh) => setUser(fresh as AuthUser)).catch(() => setUser(null));
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [enabled, user?.id]);

  async function login(email: string, password: string) {
    setBusy(true); setError("");
    try { setUser(await request("/api/auth/login", { email, password }) as AuthUser); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Sign-in failed"); }
    finally { setBusy(false); }
  }

  async function changePassword(password: string) {
    setBusy(true); setError("");
    try { await request("/api/auth/password", { password }); setUser(await request("/api/auth/me", undefined, "GET") as AuthUser); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Password change failed"); }
    finally { setBusy(false); }
  }

  async function logout() {
    await request("/api/auth/logout", {});
    setUser(null);
  }

  if (!ready) return <div className="auth-shell"><p>Connecting…</p></div>;
  if (error && !enabled) return <div className="auth-shell"><section className="auth-card"><h1>Could not reach Atandra</h1><p role="alert">{error}</p></section></div>;
  if (!enabled) return <>{children({ enabled: false, user: null, logout })}</>;
  if (user?.must_change_password) return <PasswordForm error={error} busy={busy} submit={changePassword} />;
  if (!user) return <LoginForm error={error} busy={busy} submit={login} />;
  return <>{children({ enabled, user, logout })}</>;
}

function LoginForm({ error, busy, submit }: { error: string; busy: boolean; submit: (email: string, password: string) => void }) {
  const [email, setEmail] = useState(""); const [password, setPassword] = useState("");
  return <div className="auth-shell"><form className="auth-card" onSubmit={(event) => { event.preventDefault(); submit(email, password); }}>
    <span className="auth-eyebrow">Atandra</span><h1>Sign in</h1><p>Use the account created for you by an administrator.</p>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <label>Email<input type="email" autoComplete="username" required value={email} onChange={(event) => setEmail(event.target.value)} /></label>
    <label>Password<input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>
    <button className="button primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
  </form></div>;
}

function PasswordForm({ error, busy, submit }: { error: string; busy: boolean; submit: (password: string) => void }) {
  const [password, setPassword] = useState(""); const [confirm, setConfirm] = useState("");
  const mismatch = confirm.length > 0 && password !== confirm;
  return <div className="auth-shell"><form className="auth-card" onSubmit={(event) => { event.preventDefault(); if (!mismatch) submit(password); }}>
    <span className="auth-eyebrow">Atandra</span><h1>Set your password</h1><p>Your administrator gave you a temporary password. Choose a new one to continue.</p>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <label>New password<input type="password" autoComplete="new-password" minLength={8} required value={password} onChange={(event) => setPassword(event.target.value)} /></label>
    <label>Confirm password<input type="password" autoComplete="new-password" minLength={8} required value={confirm} onChange={(event) => setConfirm(event.target.value)} /></label>
    {mismatch && <p className="auth-error">Passwords do not match.</p>}
    <button className="button primary" disabled={busy || mismatch}>{busy ? "Saving…" : "Save password"}</button>
  </form></div>;
}

export function UserAdminPage() {
  const [users, setUsers] = useState<AuthUser[]>([]); const [projects, setProjects] = useState<string[]>([]);
  const [teams, setTeams] = useState<{ id: string; name: string; members: string[] }[]>([]);
  const [grants, setGrants] = useState<Record<string, string[]>>({});
  const [email, setEmail] = useState(""); const [name, setName] = useState(""); const [password, setPassword] = useState("");
  const [role, setRole] = useState<"admin" | "member">("member"); const [selected, setSelected] = useState<string[]>([]);
  const [resetId, setResetId] = useState(""); const [resetPassword, setResetPassword] = useState("");
  const [teamId, setTeamId] = useState(""); const [teamName, setTeamName] = useState(""); const [teamMembers, setTeamMembers] = useState<string[]>([]);
  const [error, setError] = useState(""); const [busy, setBusy] = useState(false);
  async function load() {
    try {
      const [rows, projectRows, teamRows] = await Promise.all([request("/api/auth/users", undefined, "GET"), request("/api/auth/projects", undefined, "GET"), request("/api/auth/teams", undefined, "GET")]);
      setUsers(rows as AuthUser[]); setProjects(projectRows as string[]); setTeams(teamRows as { id: string; name: string; members: string[] }[]);
      setGrants((current) => Object.fromEntries((rows as AuthUser[]).map((row) => [row.id, current[row.id] || row.projects])));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not load users"); }
  }
  useEffect(() => { void load(); }, []);
  async function create(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      await request("/api/auth/users", { email, name, password, role, projects: selected });
      setEmail(""); setName(""); setPassword(""); setSelected([]); await load();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not add user"); }
    finally { setBusy(false); }
  }
  async function change(row: AuthUser, patch: Partial<AuthUser>) {
    setError("");
    try { await request(`/api/auth/users/${row.id}`, patch); await load(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Could not update user"); }
  }
  async function resetUserPassword(row: AuthUser) {
    setError("");
    try { await request(`/api/auth/users/${row.id}`, { password: resetPassword }); setResetId(""); setResetPassword(""); await load(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Could not reset password"); }
  }
  async function saveTeam(event: React.FormEvent) {
    event.preventDefault(); setError("");
    try {
      await request(teamId ? `/api/auth/teams/${teamId}` : "/api/auth/teams",
        { name: teamName, members: teamMembers }, teamId ? "PATCH" : "POST");
      setTeamId(""); setTeamName(""); setTeamMembers([]); await load();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not save team"); }
  }
  return <div className="user-admin">
    <div className="page-head"><h1>Users</h1><p>Add accounts and choose which projects each person can access.</p></div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <form className="auth-card user-form" onSubmit={create}>
      <h2>Add user</h2>
      <label>Name<input required value={name} onChange={(event) => setName(event.target.value)} /></label>
      <label>Email<input type="email" required value={email} onChange={(event) => setEmail(event.target.value)} /></label>
      <label>Temporary password<input type="password" minLength={8} required value={password} onChange={(event) => setPassword(event.target.value)} /><small>At least 8 characters. The user must change it at first sign-in.</small></label>
      <label>Role<select value={role} onChange={(event) => setRole(event.target.value as "admin" | "member")}><option value="member">Member</option><option value="admin">Admin</option></select></label>
      {role === "member" && <fieldset><legend>Project access</legend>{projects.length ? projects.map((project) => <label className="project-check" key={project}><input type="checkbox" checked={selected.includes(project)} onChange={(event) => setSelected((current) => event.target.checked ? [...current, project] : current.filter((item) => item !== project))} />{project}</label>) : <p>No projects are configured yet.</p>}</fieldset>}
      <button className="button primary" disabled={busy}>{busy ? "Adding…" : "Add user"}</button>
    </form>
    <section className="auth-card"><h2>Current users</h2>{users.length ? <ul className="user-list">{users.map((row) => <li key={row.id}>
      <div><strong>{row.name}</strong><small>{row.email}</small><small>{row.role === "admin" ? "All projects" : row.projects.join(", ") || "No project access"}</small></div>
      <div className="user-controls"><select aria-label={`Role for ${row.email}`} value={row.role} onChange={(event) => {
        const nextRole = event.target.value as AuthUser["role"];
        void change(row, { role: nextRole, projects: nextRole === "member" ? row.projects : [] });
      }}><option value="member">Member</option><option value="admin">Admin</option></select>
      <button className="button compact" onClick={() => void change(row, { active: !row.active })}>{row.active ? "Deactivate" : "Reactivate"}</button></div>
      {row.role === "member" && <div className="user-projects">{projects.map((project) => <label className="project-check" key={project}><input type="checkbox" checked={(grants[row.id] || []).includes(project)} onChange={(event) => setGrants((current) => ({ ...current, [row.id]: event.target.checked ? [...(current[row.id] || []), project] : (current[row.id] || []).filter((item) => item !== project) }))} />{project}</label>)}
        <button className="button compact" onClick={() => void change(row, { projects: grants[row.id] || [] })}>Save project access</button></div>}
      <div className="user-projects"><button className="button compact" onClick={() => setResetId(resetId === row.id ? "" : row.id)}>Set temporary password</button>
        {resetId === row.id && <><input aria-label={`Temporary password for ${row.email}`} type="password" minLength={8} value={resetPassword} onChange={(event) => setResetPassword(event.target.value)} placeholder="At least 8 characters" />
          <button className="button compact" disabled={resetPassword.length < 8} onClick={() => void resetUserPassword(row)}>Reset and require change</button></>}</div>
    </li>)}</ul> : <p>No users yet.</p>}</section>
    <section className="auth-card team-admin"><h2>Teams</h2><p>Teams are assignment groups. A user still needs project access to open an incident.</p>
      <form className="stack" onSubmit={(event) => void saveTeam(event)}>
        <label>Team name<input required value={teamName} onChange={(event) => setTeamName(event.target.value)} /></label>
        <fieldset><legend>Team members</legend>{users.filter((user) => user.active).map((user) => <label className="project-check" key={user.id}>
          <input type="checkbox" checked={teamMembers.includes(user.id)} onChange={(event) => setTeamMembers((current) => event.target.checked ? [...current, user.id] : current.filter((id) => id !== user.id))} />{user.name} · {user.email}</label>)}
          {!users.some((user) => user.active) && <p>Add an active user before creating a team.</p>}</fieldset>
        <div className="stack-inline"><button className="button primary" disabled={!teamName.trim()}>{teamId ? "Save team" : "Add team"}</button>
          {teamId && <button type="button" className="button" onClick={() => { setTeamId(""); setTeamName(""); setTeamMembers([]); }}>Cancel</button>}</div>
      </form>
      {teams.length > 0 && <ul className="user-list">{teams.map((team) => <li key={team.id}><div><strong>{team.name}</strong>
        <small>{team.members.map((id) => users.find((user) => user.id === id)?.name || "Inactive user").join(", ") || "No members"}</small></div>
        <div className="user-controls"><button className="button compact" onClick={() => { setTeamId(team.id); setTeamName(team.name); setTeamMembers(team.members); }}>Edit</button>
          <button className="button compact" onClick={async () => { await request(`/api/auth/teams/${team.id}`, undefined, "DELETE"); await load(); }}>Delete</button></div></li>)}</ul>}
    </section>
  </div>;
}
