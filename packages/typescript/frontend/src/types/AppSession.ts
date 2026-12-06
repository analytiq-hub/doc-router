export interface AppSession {
  user: {
    id: string;
    email: string;
    name?: string | null;
    isSysadmin: boolean;
    /** Still on the bootstrap password: the app sends the user to /auth/change-password. */
    passwordChangeRequired?: boolean;
  };
  /** No token here: the browser authenticates with the httpOnly session cookie only. */
  expires: string;
}
