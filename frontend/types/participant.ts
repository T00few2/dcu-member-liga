interface ParticipantLigaCategory {
  category: string;
  status: 'ok' | 'grace' | 'over';
  upperBoundary: number | null;
  graceLimit: number | null;
  assignedRating: number;
  lastCheckedRating: number;
}

/** One row of GET /participants (backend/services/participant_rows.py). */
export interface Participant {
  name: string;
  club: string;
  zwiftId?: string;
  category: string;
  zftp: number | string;
  zmap: number | string;
  zwiftCategory: string;
  rating: number | string;
  max30Rating: number | string;
  max90Rating: number | string;
  /** vELO2 (ZwiftRacing's new rating); null when the rider has none yet. */
  velo2Rating?: number | null;
  velo2Max30Rating?: number | null;
  velo2Category?: string | null;
  /** 1 = Diamond … 10 = Copper, for velo2Category. */
  velo2CategoryRank?: number | null;
  velo2WomensCategory?: string | null;
  phenotype: string;
  racingScore: number | string;
  weightInGrams?: number | string;
  cp5s?: number | null;
  cp15s?: number | null;
  cp1min?: number | null;
  cp5min?: number | null;
  cp20min?: number | null;
  ligaCategory?: ParticipantLigaCategory | null;
}
