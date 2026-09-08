        function calculateGameTeamPick(game, picksData) {
            const teamVotes = { away: [], home: [] };
            const picksToUse = picksData || picks;
            
            ['Jarrett', 'Connor', 'Dad'].forEach(player => {
                const pick = picksToUse[player] ? picksToUse[player][game.id] : null;
                if (pick && pick.team && pick.confidence) {
                    if (pick.team === game['Away Team']) {
                        teamVotes.away.push(parseInt(pick.confidence));
                    } else if (pick.team === game['Home Team']) {
                        teamVotes.home.push(parseInt(pick.confidence));
                    }
                }
            });
            
            if (teamVotes.away.length === 0 && teamVotes.home.length === 0) {
                return null;
            }
            
            let teamPick, rawConfidence;
            
            const awaySum = teamVotes.away.reduce((a, b) => a + b, 0);
            const homeSum = teamVotes.home.reduce((a, b) => a + b, 0);
            
            if (teamVotes.away.length > teamVotes.home.length) {
                teamPick = game['Away Team'];
                rawConfidence = awaySum - homeSum;
            } else if (teamVotes.home.length > teamVotes.away.length) {
                teamPick = game['Home Team'];
                rawConfidence = homeSum - awaySum;
            } else if (teamVotes.away.length === teamVotes.home.length) {
                if (awaySum >= homeSum) {
                    teamPick = game['Away Team'];
                    rawConfidence = awaySum - homeSum;
                } else {
                    teamPick = game['Home Team'];
                    rawConfidence = homeSum - awaySum;
                }
            }
            
            return { pick: teamPick, confidence: rawConfidence };
        }

        function calculateTeamPicks(gamesParam, picksParam) {
            const teamPicks = {};
            const gamePicksWithRawConfidence = [];
            const gamesToUse = gamesParam || games;
            const picksToUse = picksParam || picks;
            
            if (!gamesToUse || !picksToUse) return teamPicks;
            
            gamesToUse.forEach(game => {
                const teamPick = calculateGameTeamPick(game, picksToUse);
                if (teamPick) {
                    gamePicksWithRawConfidence.push({
                        gameId: game.id,
                        game: game,
                        pick: teamPick.pick,
                        rawConfidence: teamPick.confidence,
                        gameTime: new Date(game['Commence Time'])
                    });
                }
            });
            
            gamePicksWithRawConfidence.sort((a, b) => {
                if (a.rawConfidence === b.rawConfidence) {
                    return b.gameTime - a.gameTime;
                }
                return a.rawConfidence - b.rawConfidence;
            });
            
            gamePicksWithRawConfidence.forEach((gamePick, index) => {
                const finalConfidencePoints = index + 1;
                
                teamPicks[gamePick.gameId] = {
                    game: gamePick.game,
                    pick: gamePick.pick,
                    confidence: finalConfidencePoints,
                    strategy: 'Calculated'
                };
            });
            
            return teamPicks;
        }

