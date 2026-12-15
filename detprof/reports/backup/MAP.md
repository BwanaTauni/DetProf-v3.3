# MAP v3 | project=DetProf-stand | entry=- | loc=20/80
# legend: U=node E=edge A=asset | col2: *=под пломбой -=живой | col5: -> = без договорных стыков (техзона) | bud:- = бюджета нет
U config detprof/config.py - 95 -> raid:off bud:- entry:no nb:seals,cli
U seals detprof/seals.py - 217 -> raid:off bud:- entry:no nb:config,cli
U cli detprof/cli.py - 235 -> raid:off bud:- entry:no nb:main,config,seals,fixtures,gate_util
U main detprof/__main__.py - 10 -> raid:off bud:- entry:no nb:cli
U schema detprof/schema.py - 214 -> raid:off bud:- entry:no nb:rules
U rules detprof/rules.py - 143 -> raid:off bud:- entry:no nb:schema
U g1 detprof/g1_integrity.py - 220 -> raid:off bud:- entry:no nb:config,seals,maplib,wavelock
U maplib detprof/maplib.py - 206 -> raid:off bud:- entry:no nb:-
U fixtures detprof/fixtures.py - 249 -> raid:off bud:- entry:no nb:schema,rules
U g2 detprof/g2_contracts.py - 250 -> raid:off bud:- entry:no nb:fixtures,schema,rules,config,gate_util
U probe detprof/probe.py - 242 -> raid:off bud:- entry:no nb:config,fixtures
U bench detprof/bench.py - 242 -> raid:off bud:- entry:no nb:config,heatmap
U heatmap detprof/heatmap.py - 137 -> raid:off bud:- entry:no nb:bench,config
U g5 detprof/g5_seams.py - 199 -> raid:off bud:- entry:no nb:g2,rules,schema
U build detprof/build.py - 248 -> raid:off bud:- entry:no nb:bench,config,fixtures,gate_util,heatmap,seals,wavelock
U brief detprof/brief.py - 99 -> raid:off bud:- entry:no nb:config,seals,wavelock
U wavelock detprof/wavelock.py - 220 -> raid:off bud:- entry:no nb:config,seals
U gate_util detprof/gate_util.py - 153 -> raid:off bud:- entry:no nb:config,probe,heatmap,fixtures
