export interface CreateTokenRequest {
    name: string;
    lifetime: number;
}

export interface AccessToken {
    id: string;
    user_id: string;
    team_id?: string;
    name: string;
    token: string;
    created_at: string;
    lifetime: number;
}