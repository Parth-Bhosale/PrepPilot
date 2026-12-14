import { lazy, Suspense, useEffect, useState } from "react";
import { currentUser, signOut } from "./auth";
import Setup from "./pages/Setup";
import SignIn from "./pages/SignIn";
import { Brand, ThemeButton } from "./ui";

const Interview = lazy(() => import("./pages/Interview"));
const ReportPage = lazy(() => import("./pages/Report"));

// Hash routes (#/session/ID, #/report/ID) need no rewrite rules on S3.
function useRoute() {
  const read = () => location.hash.replace(/^#\/?/, "").split("/");
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const update = () => setRoute(read());
    addEventListener("hashchange", update);
    return () => removeEventListener("hashchange", update);
  }, []);
  return route;
}

export default function App() {
  const [user, setUser] = useState<string | null>();
  const [page, id] = useRoute();

  const refresh = () => currentUser().then(setUser, () => setUser(null));
  useEffect(() => void refresh(), []);

  if (user === undefined) return <p className="center">Loading…</p>;
  if (!user) return <SignIn onDone={refresh} />;
  if (page === "session" && id) {
    return <Suspense fallback={<p className="center">Opening the editor…</p>}><Interview key={id} sessionId={id} /></Suspense>;
  }
  return (
    <>
      <header className="bar">
        <Brand />
        <span className="muted user">{user}</span>
        <ThemeButton />
        <button className="quiet" onClick={() => signOut().then(refresh)}>Sign out</button>
      </header>
      {page === "report" && id
        ? <Suspense fallback={<p className="center">Loading…</p>}><ReportPage key={id} sessionId={id} /></Suspense>
        : <Setup />}
    </>
  );
}
