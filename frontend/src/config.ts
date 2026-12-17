function required(name: string): string {
  const value = import.meta.env[name];
  if (!value) throw new Error(`Missing ${name}. See .env.production.example.`);
  return value;
}

// Mock sign-in can only be switched on in a development build.
export const mockAuth = import.meta.env.DEV && import.meta.env.VITE_AUTH_MODE === "mock";
export const restUrl = required("VITE_REST_URL");
export const wsUrl = required("VITE_WS_URL");
// Set when the realtime stack is deployed with EnableVoice=true. Without it the page has no voice controls.
export const identityPoolId: string | null = (!mockAuth && import.meta.env.VITE_IDENTITY_POOL_ID) || null;
export const cognito = mockAuth
  ? null
  : { userPoolId: required("VITE_USER_POOL_ID"), userPoolClientId: required("VITE_USER_POOL_CLIENT_ID") };
