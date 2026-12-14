import { Amplify } from "aws-amplify";
import * as amplify from "aws-amplify/auth";
import { cognito } from "./config";

export type SignInResult = "done" | "confirm";

const MOCK_KEY = "mock-user";

if (cognito) Amplify.configure({ Auth: { Cognito: cognito } });

export async function currentUser(): Promise<string | null> {
  if (!cognito) return sessionStorage.getItem(MOCK_KEY);
  const { tokens } = await amplify.fetchAuthSession();
  return (tokens?.idToken?.payload.email as string | undefined) ?? null;
}

/** A valid ID token. Amplify refreshes it when it has expired. */
export async function getToken(): Promise<string> {
  if (!cognito) return "mock-token";
  const { tokens } = await amplify.fetchAuthSession();
  if (!tokens?.idToken) throw new Error("Please sign in again.");
  return tokens.idToken.toString();
}

export async function signIn(email: string, password: string): Promise<SignInResult> {
  if (!cognito) {
    sessionStorage.setItem(MOCK_KEY, email);
    return "done";
  }
  const { isSignedIn, nextStep } = await amplify.signIn({ username: email, password });
  if (isSignedIn) return "done";
  if (nextStep.signInStep === "CONFIRM_SIGN_UP") return "confirm";
  throw new Error(`Sign-in needs an unsupported step: ${nextStep.signInStep}`);
}

export async function signUp(email: string, password: string): Promise<SignInResult> {
  if (!cognito) return signIn(email, password);
  await amplify.signUp({ username: email, password, options: { userAttributes: { email } } });
  return "confirm";
}

export async function confirm(email: string, password: string, code: string): Promise<SignInResult> {
  await amplify.confirmSignUp({ username: email, confirmationCode: code });
  return signIn(email, password);
}

export async function signOut(): Promise<void> {
  if (!cognito) sessionStorage.removeItem(MOCK_KEY);
  else await amplify.signOut();
}
