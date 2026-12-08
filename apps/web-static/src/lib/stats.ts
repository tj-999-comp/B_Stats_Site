export type StaticGame = {
  schedule_key: number;
  season: string;
  game_type: string | null;
  game_date: string | null;
  game_datetime: string | null;
  game_datetime_unix: number | null;
  game_ended_flg: boolean;
  home_team_id: string;
  away_team_id: string;
  home_team_score_total: number | null;
  away_team_score_total: number | null;
};

export type NamedGame = StaticGame & {
  home_team_name: string;
  away_team_name: string;
};

export type TeamStanding = {
  team_id: string;
  team_name: string;
  wins: number;
  losses: number;
  games: number;
  win_rate: number;
};

export type PlayerAverage = {
  player_id: string;
  player_name: string;
  team_name: string;
  games_played: number;
  total_points: number;
  average_points: number;
};

export type SeasonData = {
  games: NamedGame[];
  standings: TeamStanding[];
  playerAverages: PlayerAverage[];
};

export type StaticTeam = {
  team_id: string;
  team_name_j: string;
};

export type StaticGameTeamStats = {
  schedule_key: number;
  team_id: string;
  points: number | null;
  fgm: number | null;
  fga: number | null;
  total_rebounds: number | null;
  assists: number | null;
  turnovers: number | null;
};

export type StaticPlayerGameStats = {
  schedule_key: number;
  player_id: string;
  team_id: string;
  points: number | null;
  total_rebounds: number | null;
  assists: number | null;
  plus_minus: number | null;
  player_name: string;
  team_name: string;
};

export type GameDetail = {
  game: StaticGame;
  homeTeam: StaticTeam | undefined;
  awayTeam: StaticTeam | undefined;
  teamStats: StaticGameTeamStats[];
  players: StaticPlayerGameStats[];
};

type SeasonsResponse = {
  seasons: string[];
};

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '/B_Stats_Site';
const dataRoot = `${basePath}/data`;

async function loadJson<T>(path: string): Promise<T> {
  const response = await fetch(`${dataRoot}/${path}`, { cache: 'force-cache' });
  if (!response.ok) {
    throw new Error(`公開データを読み込めませんでした (${response.status})。`);
  }
  return (await response.json()) as T;
}

export async function loadSeasons() {
  const response = await loadJson<SeasonsResponse>('seasons.json');
  return response.seasons;
}

export async function loadSeasonData(season: string): Promise<SeasonData> {
  return loadJson<SeasonData>(`seasons/${encodeURIComponent(season)}.json`);
}

export async function loadGames(season: string) {
  const data = await loadSeasonData(season);
  return data.games;
}

export async function loadGameDetail(scheduleKey: number): Promise<GameDetail> {
  if (!Number.isSafeInteger(scheduleKey) || scheduleKey <= 0) {
    throw new Error('試合番号が正しくありません。');
  }
  return loadJson<GameDetail>(`games/${scheduleKey}.json`);
}

export function formatGameDate(game: Pick<StaticGame, 'game_date' | 'game_datetime' | 'game_datetime_unix'>) {
  if (game.game_date) {
    return game.game_date;
  }
  if (game.game_datetime) {
    return game.game_datetime;
  }
  if (game.game_datetime_unix) {
    return new Date(game.game_datetime_unix * 1000).toLocaleDateString('ja-JP');
  }
  return '日付不明';
}

export function displayNumber(value: number | null | undefined, digits = 0) {
  return value === null || value === undefined ? '—' : value.toFixed(digits);
}
