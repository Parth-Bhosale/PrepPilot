function required(name: string): string {
  const value = import.meta.env[name];
  if (!value) throw new Error(`Missing ${name}. See .env.production.example.`);
  return value;
}

// Mock sign-in can only be switched on in a development build.
export const mockAuth = import.meta.env.DEV && import.meta.env.VITE_AUTH_MODE === "mock";
export const restUrl = required("VITE_REST_URL");
export const wsUrl = required("VITE_WS_URL");
export const cognito = mockAuth
  ? null
  : { userPoolId: required("VITE_USER_POOL_ID"), userPoolClientId: required("VITE_USER_POOL_CLIENT_ID") };
