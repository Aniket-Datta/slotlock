export type Role = "user" | "organizer" | "admin";

export type UserOut = {
  id: string;
  email: string;
  role: Role;
  created_at: string;
};

export type TokenResponse = {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
};
