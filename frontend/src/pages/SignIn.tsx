import { useState, type FormEvent } from "react";
import { confirm, signIn, signUp } from "../auth";
import { mockAuth } from "../config";
import { Brand, ThemeButton } from "../ui";

type Mode = "in" | "up" | "confirm";
const TITLES: Record<Mode, string> = { in: "Sign in", up: "Create account", confirm: "Confirm your email" };

export default function SignIn({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState<Mode>("in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = mode === "in" ? await signIn(email, password)
        : mode === "up" ? await signUp(email, password)
        : await confirm(email, password, code.trim());
      if (result === "done") onDone();
      else setMode("confirm");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="entry">
      <header className="bar"><Brand /><ThemeButton /></header>
      <Preview />
      <main>
      <h1>{TITLES[mode]}</h1>
      {mockAuth && <p className="note">Development mode. Any email and password will work.</p>}
      <form onSubmit={submit}>
        {mode === "confirm" ? (
          <label>Code sent to {email}
            <input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="one-time-code" inputMode="numeric" required autoFocus />
          </label>
        ) : (
          <>
            <label>Email
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
            </label>
            <label>Password
              <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={mode === "up" ? 10 : undefined}
                autoComplete={mode === "up" ? "new-password" : "current-password"} required />
            </label>
            {mode === "up" && <p className="muted">At least 10 characters, with upper case, lower case and a number.</p>}
          </>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{TITLES[mode]}</button>
      </form>
      <button className="quiet" onClick={() => { setMode(mode === "in" ? "up" : "in"); setError(""); }}>
        {mode === "in" ? "Create an account" : "Back to sign in"}
      </button>
      </main>
    </div>
  );
}

/** A still from the product, so a new visitor sees what they are signing in to. */
function Preview() {
  return (
    <section className="preview">
      <h2>Practise out loud, with someone who asks why.</h2>
      <p>Solve a coding problem while an AI interviewer follows your code, asks questions and gives hints without giving the answer away.</p>
      <div className="still" aria-hidden="true">
        <pre>{"seen = {}\nfor i, x in enumerate(nums):\n    if target - x in seen:\n        print(seen[target - x], i)\n    seen[x] = i"}</pre>
        <p className="message interviewer">Why a dictionary here rather than a list?</p>
        <p className="message candidate">Lookups take constant time, so one pass is enough.</p>
      </div>
    </section>
  );
}
