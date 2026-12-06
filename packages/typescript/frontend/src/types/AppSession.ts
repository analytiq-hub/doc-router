export interface AppSession {
  user: {
    id: string;
    email: string;
    name?: string | null;
    isSysadmin: boolean;
  };
  /** No token here: the browser authenticates with the httpOnly session cookie only. */
  expires: string;
}
