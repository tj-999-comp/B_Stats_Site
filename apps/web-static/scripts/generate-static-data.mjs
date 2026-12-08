import { createClient } from '@supabase/supabase-js';
import { mkdir, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const appDirectory = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const publicDirectory = path.join(appDirectory, 'public');
const outputDirectory = path.join(publicDirectory, 'data');
const temporaryDirectory = path.join(publicDirectory, '.data-tmp');
const pageSize = 1000;

const supabaseUrl = process.env.SUPABASE_URL;
const supabaseSecretKey = process.env.SUPABASE_SECRET_KEYS;

if (!supabaseUrl || !supabaseSecretKey) {
  throw new Error('SUPABASE_URL と SUPABASE_SECRET_KEYS を実行環境に設定してください。');
}

const supabase = createClient(supabaseUrl, supabaseSecretKey, {
  auth: {
    autoRefreshToken: false,
    detectSessionInUrl: false,
    persistSession: false,
  },
});

async function fetchAllRows(table, columns, orderBy, filters = []) {
  const rows = [];
  let offset = 0;

  while (true) {
    let query = supabase.from(table).select(columns);
    for (const [column, value] of filters) {
      query = query.eq(column, value);
    }
    for (const column of orderBy) {
      query = query.order(column, { ascending: true });
    }
    const { data, error } = await query.range(offset, offset + pageSize - 1);
    if (error) {
      throw new Error(`Supabaseの ${table} を読み取れませんでした: ${error.message}`);
    }

    rows.push(...(data ?? []));
    if (!data || data.length < pageSize) {
      return rows;
    }
    offset += pageSize;
  }
}

async function writeJson(relativePath, value) {
  const destination = path.join(temporaryDirectory, relativePath);
  await mkdir(path.dirname(destination), { recursive: true });
  await writeFile(destination, `${JSON.stringify(value)}\n`, 'utf8');
}

function compareNewestFirst(left, right) {
  return (right.game_datetime_unix ?? 0) - (left.game_datetime_unix ?? 0)
    || (right.game_date ?? '').localeCompare(left.game_date ?? '')
    || right.schedule_key - left.schedule_key;
}

function isCompleted(game) {
  return game.game_ended_flg
    && game.home_team_score_total !== null
    && game.away_team_score_total !== null;
}

function hasPositivePlayTime(playTime) {
  if (typeof playTime !== 'string') {
    return false;
  }
  const digits = playTime.match(/\d+/g);
  return Boolean(digits?.some((part) => Number(part) > 0));
}

function getStandings(games, teamsById) {
  const records = new Map();
  for (const [teamId] of teamsById) {
    records.set(teamId, { wins: 0, losses: 0 });
  }

  for (const game of games.filter(isCompleted)) {
    const home = records.get(game.home_team_id) ?? { wins: 0, losses: 0 };
    const away = records.get(game.away_team_id) ?? { wins: 0, losses: 0 };
    if (game.home_team_score_total > game.away_team_score_total) {
      home.wins += 1;
      away.losses += 1;
    } else if (game.home_team_score_total < game.away_team_score_total) {
      home.losses += 1;
      away.wins += 1;
    }
    records.set(game.home_team_id, home);
    records.set(game.away_team_id, away);
  }

  return Array.from(records.entries())
    .map(([teamId, record]) => ({
      team_id: teamId,
      team_name: teamsById.get(teamId)?.team_name_j ?? teamId,
      wins: record.wins,
      losses: record.losses,
      games: record.wins + record.losses,
      win_rate: record.wins + record.losses > 0 ? record.wins / (record.wins + record.losses) : 0,
    }))
    .filter((standing) => standing.games > 0)
    .sort((left, right) => right.wins - left.wins
      || right.win_rate - left.win_rate
      || left.team_name.localeCompare(right.team_name, 'ja'));
}

function getPlayerAverages(seasonGames, seasonStats, teamsById, playersById, gamesById) {
  const aggregate = new Map();

  for (const row of seasonStats) {
    if (!hasPositivePlayTime(row.play_time) || row.points === null || !playersById.has(row.player_id)) {
      continue;
    }

    const game = gamesById.get(row.schedule_key);
    if (!game) {
      continue;
    }

    const current = aggregate.get(row.player_id) ?? {
      team_id: row.team_id,
      games: 0,
      points: 0,
      latestGame: null,
    };
    current.games += 1;
    current.points += row.points;
    if (!current.latestGame || compareNewestFirst(game, current.latestGame) < 0) {
      current.latestGame = game;
      current.team_id = row.team_id;
    }
    aggregate.set(row.player_id, current);
  }

  return Array.from(aggregate.entries())
    .map(([playerId, value]) => ({
      player_id: playerId,
      player_name: playersById.get(playerId)?.player_name_j ?? playerId,
      team_name: teamsById.get(value.team_id)?.team_name_j ?? value.team_id,
      games_played: value.games,
      total_points: value.points,
      average_points: value.points / value.games,
    }))
    .sort((left, right) => right.average_points - left.average_points
      || right.games_played - left.games_played
      || left.player_name.localeCompare(right.player_name, 'ja'));
}

async function main() {
  const [games, teams, players, teamStats, playerStats] = await Promise.all([
    fetchAllRows(
      'games',
      'schedule_key,season,game_type,game_date,game_datetime,game_datetime_unix,game_ended_flg,home_team_id,away_team_id,home_team_score_total,away_team_score_total',
      ['schedule_key'],
    ),
    fetchAllRows('teams', 'team_id,team_name_j', ['team_id']),
    fetchAllRows('players', 'player_id,player_name_j,entity_type', ['player_id'], [['entity_type', 'player']]),
    fetchAllRows(
      'game_team_stats',
      'schedule_key,team_id,points,fgm,fga,total_rebounds,assists,turnovers',
      ['schedule_key', 'team_id'],
    ),
    fetchAllRows(
      'player_game_stats',
      'schedule_key,player_id,team_id,play_time,points,total_rebounds,assists,plus_minus',
      ['schedule_key', 'player_id'],
    ),
  ]);

  if (games.length === 0) {
    throw new Error('games にデータがないため、公開用JSONを生成しません。');
  }

  const gamesById = new Map(games.map((game) => [game.schedule_key, game]));
  const teamsById = new Map(teams.map((team) => [team.team_id, team]));
  const playersById = new Map(players.map((player) => [player.player_id, player]));
  const teamStatsByGame = new Map();
  for (const stats of teamStats) {
    const rows = teamStatsByGame.get(stats.schedule_key) ?? [];
    rows.push(stats);
    teamStatsByGame.set(stats.schedule_key, rows);
  }
  const playerStatsByGame = new Map();
  for (const stats of playerStats) {
    const rows = playerStatsByGame.get(stats.schedule_key) ?? [];
    rows.push(stats);
    playerStatsByGame.set(stats.schedule_key, rows);
  }

  const seasons = Array.from(new Set(games.map((game) => game.season).filter(Boolean))).sort().reverse();
  if (seasons.some((season) => !/^\d{4}-\d{2}$/.test(season))) {
    throw new Error('games.season に想定外の形式があり、公開データを生成しません。');
  }

  await rm(temporaryDirectory, { recursive: true, force: true });
  await mkdir(temporaryDirectory, { recursive: true });
  try {
    await writeJson('seasons.json', { seasons });

    for (const season of seasons) {
      const seasonGames = games.filter((game) => game.season === season).sort(compareNewestFirst);
      const namedGames = seasonGames.map((game) => ({
        ...game,
        home_team_name: teamsById.get(game.home_team_id)?.team_name_j ?? game.home_team_id,
        away_team_name: teamsById.get(game.away_team_id)?.team_name_j ?? game.away_team_id,
      }));
      const seasonScheduleKeys = new Set(seasonGames.map((game) => game.schedule_key));
      const seasonStats = playerStats.filter((row) => seasonScheduleKeys.has(row.schedule_key));
      await writeJson(`seasons/${season}.json`, {
        games: namedGames,
        standings: getStandings(seasonGames, teamsById),
        playerAverages: getPlayerAverages(seasonGames, seasonStats, teamsById, playersById, gamesById),
      });
    }

    for (const game of games) {
      const detailPlayers = (playerStatsByGame.get(game.schedule_key) ?? [])
        .filter((row) => playersById.has(row.player_id))
        .map((row) => ({
          schedule_key: row.schedule_key,
          player_id: row.player_id,
          team_id: row.team_id,
          points: row.points,
          total_rebounds: row.total_rebounds,
          assists: row.assists,
          plus_minus: row.plus_minus,
          player_name: playersById.get(row.player_id)?.player_name_j ?? row.player_id,
          team_name: teamsById.get(row.team_id)?.team_name_j ?? row.team_id,
        }))
        .sort((left, right) => left.team_id.localeCompare(right.team_id)
          || (right.points ?? 0) - (left.points ?? 0));

      await writeJson(`games/${game.schedule_key}.json`, {
        game,
        homeTeam: teamsById.get(game.home_team_id),
        awayTeam: teamsById.get(game.away_team_id),
        teamStats: teamStatsByGame.get(game.schedule_key) ?? [],
        players: detailPlayers,
      });
    }

    await rm(outputDirectory, { recursive: true, force: true });
    await rename(temporaryDirectory, outputDirectory);
  } catch (error) {
    await rm(temporaryDirectory, { recursive: true, force: true });
    throw error;
  }

  console.log(`Generated public data: ${seasons.length} seasons, ${games.length} games.`);
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : '公開データの生成に失敗しました。');
  process.exitCode = 1;
});
