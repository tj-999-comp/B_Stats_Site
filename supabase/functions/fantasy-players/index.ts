// Follow this setup guide to integrate the Deno language server with your editor:
// https://deno.land/manual/getting_started/setup_your_environment
// This enables autocomplete, go to definition, etc.

// Setup type definitions for built-in Supabase Runtime APIs
import "@supabase/functions-js/edge-runtime.d.ts";
import { withSupabase } from "@supabase/server";

console.log("Hello from Functions!");

// Public get endpoint for fantasy player CSV data.

function isValidDate(value: string | null): value is string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value;
}

function getSeasonStartYear(date: string): number | null {
  const year = Number(date.slice(0, 4));
  const month = Number(date.slice(5, 7));

  if (month >= 10) return year;
  if (month >= 1 && month <= 5) return year - 1;

  return null;
}

function formatSeason(startYear: number): string {
  return `${startYear}-${String((startYear + 1) % 100).padStart(2, "0")}`;
}

function hasPositivePlayTime(value: string | null): boolean {
  const match = value?.trim().match(/^(\d+):(\d{2})$/);
  if (!match) return false;
  const seconds = Number(match[1]) * 60 + Number(match[2]);
  return seconds > 0;
}

function toCsvCell(value: string | number | null): string {
  if (value === null) return "";

  const text = String(value);
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

async function fetchScheduleDays(
  year: number,
  month: number,
): Promise<number[]> {
  const url = new URL("https://www.bleague.jp/schedule/");
  url.search = new URLSearchParams({
    year: String(year),
    mon: String(month).padStart(2, "0"),
    tab: "1",
  }).toString();

  const response = await fetch(url, {
    signal: AbortSignal.timeout(10_000),
  });

  if (!response.ok) {
    throw new Error("Failed to fetch schedule page");
  }

  const html = await response.text();
  const days = Array.from(
    html.matchAll(/data-day=["'](\d{1,2})["']/g),
    (match) => Number(match[1]),
  );

  return [...new Set(days)].sort((a, b) => a - b);
}

async function fetchScheduleTopics(
  seasonStartYear: number,
  date: string,
): Promise<string[]> {
  const [, month, day] = date.split("-");
  const url = new URL("https://www.bleague.jp/schedule/");
  url.search = new URLSearchParams({
    data_format: "json",
    year: String(seasonStartYear),
    mon: month,
    day,
    tab: "1",
    event: "",
    club: "",
  }).toString();

  const response = await fetch(url, {
    headers: {
      Accept: "application/json, text/javascript, */*; q=0.01",
      "X-Requested-With": "XMLHttpRequest",
      Referer: "https://www.bleague.jp/schedule/",
    },
    signal: AbortSignal.timeout(10_000),
  });

  if (!response.ok) {
    throw new Error("Failed to fetch schedule data");
  }

  const payload = await response.json() as { topics?: unknown };
  if (
    !Array.isArray(payload.topics) ||
    !payload.topics.every((topic) => typeof topic === "string")
  ) {
    throw new Error("Unexpected schedule response");
  }

  return payload.topics;
}

type ScheduleGame = {
  scheduleKey: string;
  homeTeamName: string;
  awayTeamName: string;
};

function parseScheduleGames(topics: string[]): ScheduleGame[] {
  const games: ScheduleGame[] = [];
  const seen = new Set<string>();

  for (const topic of topics) {
    const items = topic.match(
      /<li\b[^>]*class=["'][^"']*\blist-item\b[^"']*["'][^>]*>[\s\S]*?<\/li>/gi,
    ) ?? [];

    for (const item of items) {
      const scheduleKey = item.match(/\bid=["'](\d+)["']/i)?.[1] ??
        item.match(/[?&]ScheduleKey=(\d+)/i)?.[1];
      const homeTeamName = item.match(
        /class=["']team\s+home["'][^>]*>[\s\S]*?class=["']team-name["'][^>]*>([^<]*)/i,
      )?.[1]?.trim();
      const awayTeamName = item.match(
        /class=["']team\s+away["'][^>]*>[\s\S]*?class=["']team-name["'][^>]*>([^<]*)/i,
      )?.[1]?.trim();

      if (
        !scheduleKey || !homeTeamName || !awayTeamName || seen.has(scheduleKey)
      ) {
        continue;
      }

      seen.add(scheduleKey);
      games.push({ scheduleKey, homeTeamName, awayTeamName });
    }
  }

  return games;
}

export default {
  fetch: withSupabase({ auth: "none" }, async (req, ctx) => {
    try {
      if (req.method !== "GET") {
        return new Response("Method Not Allowed", {
          status: 405,
          headers: { Allow: "GET" },
        });
      }

      const date = new URL(req.url).searchParams.get("date");
      if (!isValidDate(date)) {
        return Response.json(
          { error: "date must be YYYY-MM-DD" },
          { status: 400 },
        );
      }

      const seasonStartYear = getSeasonStartYear(date);

      if (seasonStartYear === null) {
        return Response.json(
          { error: "no upcoming games remain in this season" },
          { status: 404 },
        );
      }
      const season = formatSeason(seasonStartYear);

      const requestedYear = Number(date.slice(0, 4));
      const requestedMonth = Number(date.slice(5, 7));
      const requestedDay = Number(date.slice(8, 10));

      let calendarYear = requestedYear;
      let calendarMonth = requestedMonth;
      let nextGameDate: string | null = null;

      while (
        calendarYear < seasonStartYear + 1 ||
        (calendarYear === seasonStartYear + 1 && calendarMonth <= 5)
      ) {
        const scheduleDays = await fetchScheduleDays(
          seasonStartYear,
          calendarMonth,
        );

        const minimumday =
          calendarYear === requestedYear && calendarMonth === requestedMonth
            ? requestedDay
            : 1;
        const nextGameDay = scheduleDays.find((day) => day >= minimumday);

        if (nextGameDay !== undefined) {
          nextGameDate = `${calendarYear}-${
            String(calendarMonth).padStart(2, "0")
          }-${String(nextGameDay).padStart(2, "0")}`;
          break;
        }
        if (calendarMonth === 12) {
          calendarYear += 1;
          calendarMonth = 1;
        } else {
          calendarMonth += 1;
        }
      }

      if (nextGameDate === null) {
        return Response.json(
          { error: "no upcoming games remain in this season" },
          { status: 404 },
        );
      }
      const scheduleTopics = await fetchScheduleTopics(
        seasonStartYear,
        nextGameDate,
      );
      const scheduleGames = await parseScheduleGames(scheduleTopics);

      const { data: teams, error: teamsError } = await ctx.supabaseAdmin.from(
        "teams",
      ).select("team_id, team_name_j, team_short_name_j");

      if (teamsError || !teams) {
        return Response.json(
          { error: "failed to read data" },
          { status: 500 },
        );
      }
      const teamsByName = new Map();
      for (const team of teams) {
        teamsByName.set(team.team_name_j, team);

        if (team.team_short_name_j) {
          teamsByName.set(team.team_short_name_j, team);
        }
      }

      const gameWithTeams: {
        schedule_key: string;
        home_team_id: string;
        home_team_name: string;
        away_team_id: string;
        away_team_name: string;
      }[] = [];

      for (const game of scheduleGames) {
        const homeTeam = teamsByName.get(game.homeTeamName);
        const awayTeam = teamsByName.get(game.awayTeamName);

        if (!homeTeam || !awayTeam) {
          return Response.json(
            { error: "failed to read data" },
            { status: 500 },
          );
        }

        gameWithTeams.push({
          schedule_key: game.scheduleKey,
          home_team_id: homeTeam.team_id,
          home_team_name: homeTeam.team_name_j,
          away_team_id: awayTeam.team_id,
          away_team_name: awayTeam.team_name_j,
        });
      }

      if (gameWithTeams.length === 0) {
        return Response.json(
          { error: "failed to read data" },
          { status: 500 },
        );
      }

      const scheduledTeamIds = [
        ...new Set(
          gameWithTeams.flatMap((game) => [
            game.home_team_id,
            game.away_team_id,
          ]),
        ),
      ];

      const { data: affiliations, error: affiliationsError } = await ctx
        .supabaseAdmin.from("player_affiliations").select(
          "player_id, team_id, players!inner(player_name_j, position)",
        ).in("team_id", scheduledTeamIds).is("valid_to", null);

      if (affiliationsError || !affiliations) {
        return Response.json(
          { error: "failed to read data" },
          { status: 500 },
        );
      }

      const candidatePlayers = affiliations.flatMap((affiliation) => {
        const playerRelation = affiliation.players as unknown as
          | { player_name_j: string; position: string | null }
          | { player_name_j: string; position: string | null }[]
          | null;
        const player = Array.isArray(playerRelation)
          ? playerRelation[0]
          : playerRelation;
        if (!player) return [];
        return [{
          player_id: affiliation.player_id,
          team_id: affiliation.team_id,
          player_name: player.player_name_j,
          position: player.position,
        }];
      });

      const candidatePlayerIds = [
        ...new Set(candidatePlayers.map((player) => player.player_id)),
      ];

      type PlayerStatsRow = {
        player_id: string;
        play_time: string | null;
        points: number | null;
        total_rebounds: number | null;
        assists: number | null;
        steals: number | null;
        blocks: number | null;
        fouls_drawn: number | null;
        turnovers: number | null;
        blocks_received: number | null;
        fouls: number | null;
        fga: number | null;
        fgm: number | null;
        fta: number | null;
        ftm: number | null;
        efficiency: number | null;
      };

      const playerStats: PlayerStatsRow[] = [];
      const pageSize = 1000;

      for (
        let offset = 0;
        candidatePlayerIds.length > 0;
        offset += pageSize
      ) {
        const { data: page, error: playerStatsError } = await ctx.supabaseAdmin
          .from("player_game_stats")
          .select(`
            player_id,
            play_time,
            points,
            total_rebounds,
            assists,
            steals,
            blocks,
            fouls_drawn,
            turnovers,
            blocks_received,
            fouls,
            fga,
            fgm,
            fta,
            ftm,
            efficiency,
            games!inner(season, game_date, game_ended_flg)
          `)
          .in("player_id", candidatePlayerIds)
          .eq("games.season", season)
          .lt("games.game_date", nextGameDate)
          .eq("games.game_ended_flg", true)
          .order("schedule_key", { ascending: true })
          .order("player_id", { ascending: true })
          .range(offset, offset + pageSize - 1);
        if (playerStatsError || !page) {
          return Response.json(
            { error: "failed to read data" },
            { status: 500 },
          );
        }

        playerStats.push(...page);

        if (page.length < pageSize) break;
      }

      const averageFields = [
        "points",
        "total_rebounds",
        "assists",
        "steals",
        "blocks",
        "fouls_drawn",
        "turnovers",
        "blocks_received",
        "fouls",
        "fga",
        "fgm",
        "fta",
        "ftm",
        "efficiency",
      ] as const;

      type AverageField = (typeof averageFields)[number];

      type PlayerStatAggregate = {
        games_played: number;
        sums: Record<AverageField, number>;
        complete: Record<AverageField, boolean>;
      };

      const aggregates = new Map<string, PlayerStatAggregate>();

      for (const row of playerStats) {
        if (!hasPositivePlayTime(row.play_time)) continue;

        let aggregate = aggregates.get(row.player_id);

        if (!aggregate) {
          const sums = Object.fromEntries(
            averageFields.map((field) => [field, 0]),
          ) as Record<AverageField, number>;

          const complete = Object.fromEntries(
            averageFields.map((field) => [field, true]),
          ) as Record<AverageField, boolean>;

          aggregate = { games_played: 0, sums, complete };
          aggregates.set(row.player_id, aggregate);
        }

        aggregate.games_played += 1;

        for (const field of averageFields) {
          const value = row[field];

          if (typeof value !== "number") {
            aggregate.complete[field] = false;
            continue;
          }
          aggregate.sums[field] += value;
        }
      }

      const averageStatsByPlayer = new Map<
        string,
        {
          games_played: number;
          averages: Record<AverageField, number | null>;
        }
      >();

      for (const [playerId, aggregate] of aggregates) {
        const averages = Object.fromEntries(
          averageFields.map((field) => [
            field,
            aggregate.complete[field]
              ? aggregate.sums[field] / aggregate.games_played
              : null,
          ]),
        ) as Record<AverageField, number | null>;

        averageStatsByPlayer.set(playerId, {
          games_played: aggregate.games_played,
          averages,
        });
      }

      const fantasyPlayers = gameWithTeams.flatMap((game) =>
        candidatePlayers
          .filter(
            (player) =>
              player.team_id === game.home_team_id ||
              player.team_id === game.away_team_id,
          )
          .flatMap((player) => {
            const playerAverage = averageStatsByPlayer.get(player.player_id);

            // 今季に正の出場時間がない選手は一覧に含めない
            if (!playerAverage) return [];

            const isHomeTeam = player.team_id === game.home_team_id;

            return [{
              game_date: nextGameDate,
              season,
              schedule_key: game.schedule_key,
              team_id: player.team_id,
              team_name: isHomeTeam ? game.home_team_name : game.away_team_name,
              opponent_team_id: isHomeTeam
                ? game.away_team_id
                : game.home_team_id,
              player_id: player.player_id,
              player_name: player.player_name,
              position: player.position,
              games_played: playerAverage.games_played,
              average_points: playerAverage.averages.points,
              average_total_rebounds: playerAverage.averages.total_rebounds,
              average_assists: playerAverage.averages.assists,
              average_steals: playerAverage.averages.steals,
              average_blocks: playerAverage.averages.blocks,
              average_fouls_drawn: playerAverage.averages.fouls_drawn,
              average_turnovers: playerAverage.averages.turnovers,
              average_blocks_received: playerAverage.averages.blocks_received,
              average_fouls: playerAverage.averages.fouls,
              average_fga: playerAverage.averages.fga,
              average_fgm: playerAverage.averages.fgm,
              average_fta: playerAverage.averages.fta,
              average_ftm: playerAverage.averages.ftm,
              average_eff: playerAverage.averages.efficiency,
            }];
          })
      );

      fantasyPlayers.sort((a, b) => {
        if (a.average_eff === null && b.average_eff !== null) return 1;
        if (a.average_eff !== null && b.average_eff === null) return -1;

        if (a.average_eff !== null && b.average_eff !== null) {
          const byEff = b.average_eff - a.average_eff;
          if (byEff !== 0) return byEff;
        }
        return a.schedule_key.localeCompare(b.schedule_key) ||
          a.team_id.localeCompare(b.team_id) ||
          a.player_id.localeCompare(b.player_id);
      });

      console.log("fantasy-players counts", {
        date,
        nextGameDate,
        games: gameWithTeams.length,
        affiliations: affiliations.length,
        candidates: candidatePlayers.length,
        statsRows: playerStats.length,
        averagedPlayers: averageStatsByPlayer.size,
        outputRows: fantasyPlayers.length,
      });

      const csvColumns = [
        "game_date",
        "season",
        "schedule_key",
        "team_id",
        "team_name",
        "opponent_team_id",
        "player_id",
        "player_name",
        "position",
        "games_played",
        "average_points",
        "average_total_rebounds",
        "average_assists",
        "average_steals",
        "average_blocks",
        "average_fouls_drawn",
        "average_turnovers",
        "average_blocks_received",
        "average_fouls",
        "average_fga",
        "average_fgm",
        "average_fta",
        "average_ftm",
        "average_eff",
      ] as const;

      const csvLines = fantasyPlayers.map((player) =>
        csvColumns.map((column) => toCsvCell(player[column])).join(",")
      );

      const csv = [
        csvColumns.join(","),
        ...csvLines,
      ].join("\n");

      return new Response(csv, {
        headers: {
          "Content-Type": "text/csv; charset=utf-8",
        },
      });
    } catch {
      return Response.json(
        { error: "failed to process request" },
        { status: 500 },
      );
    }
  }),
};

/* To invoke locally:

  1. Run `supabase start` (see: https://supabase.com/docs/reference/cli/supabase-start)
  2. Make an HTTP request:
  curl -i --location 'http://127.0.0.1:54321/functions/v1/fantasy-players?date=2026-12-11'

*/
