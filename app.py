from flask import Flask, render_template, request, jsonify, send_from_directory, redirect, url_for
import uuid
import time
from game import Game
import json
import os
import threading
import logging
from logging.handlers import RotatingFileHandler
import traceback

app = Flask(__name__)
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400

#logging
activity_log = logging.getLogger("activity")
activity_log.setLevel(logging.INFO)
activity_handl = RotatingFileHandler(
    "logs/activity.log",
    maxBytes=5_000_000,  # 5 MB
    backupCount=1,
    encoding="utf-8"
)
formatter = logging.Formatter(
    "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
activity_handl.setFormatter(formatter)
activity_log.addHandler(activity_handl)



# Load translations
LANGUAGES = {'en', 'zh'}
TRANSLATIONS = {}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

for lang in LANGUAGES:
    with open(os.path.join(BASE_DIR, 'static', 'translations', f'{lang}.json'), 'r', encoding='utf-8') as f:
        TRANSLATIONS[lang] = json.load(f)

# Game state
games = {}  # game_id -> game_state
players = {}  # player_id -> player_info

ERROR_KEY_MAP = {
    'Invalid play': 'invalid_play',
    'Not your turn': 'not_your_turn',
    'Game is full': 'game_full',
    'Game not found': 'game_not_found',
    'Cannot pass on your turn to start a combo': 'cannot_pass_combo'
}

def translate_error(error_msg, lang='en'):
    """Translate error message using translation key mapping"""
    key = ERROR_KEY_MAP.get(error_msg, error_msg)
    return TRANSLATIONS.get(lang, {}).get(key, error_msg)

@app.route('/')
def home_redirect():
    return redirect(url_for('home', lang='en'))

@app.route('/<lang>/')
def home(lang):
    if lang not in LANGUAGES:
        return redirect(url_for('home', lang='en'))
    return render_template('index.html', translations=TRANSLATIONS[lang], lang=lang)

@app.route('/google146aae795db1900e.html')
def google_verification():
    return send_from_directory('.', 'google146aae795db1900e.html')

@app.route('/sitemap.xml')
def sitemap():
    return send_from_directory('.', 'sitemap.xml')

@app.route('/robots.txt')
def robots():
    return send_from_directory('.', 'robots.txt')


@app.route('/room/<game_id>')
def room_redirect(game_id):
    return redirect(url_for('room', lang='en', game_id=game_id))

@app.route('/<lang>/room/<game_id>')
def room(lang, game_id):
    if lang not in LANGUAGES:
        return redirect(url_for('room', lang='en', game_id=game_id))
    return render_template('index.html', translations=TRANSLATIONS[lang], lang=lang)

@app.route('/api/create_game', methods=['POST'])
def create_game():
    game_id = str(uuid.uuid4())[:4]
    games[game_id] = Game(game_id)
    activity_log.info(f"Game {game_id} created")
    return jsonify({'game_id': game_id})

@app.route('/api/join_game', methods=['POST'])
def join_game():
    data = request.json
    game_id = data['game_id']
    player_name = data['player_name']
    lang = data.get('lang', 'en')

    if game_id not in games:
        translated_msg = translate_error('Game not found', lang)
        activity_log.warning(f"Player ({player_name}) requested to connect to game {game_id}, game not found")
        return jsonify({'success': False, 'message': translated_msg}), 404

    game = games[game_id]
    success, player_id, error_msg = game.join_player(player_name)

    if not success:
        translated_msg = translate_error(error_msg, lang)
        activity_log.error(f"Player ({player_name}) failed to connect to game {game_id}")
        return jsonify({'success': False, 'message': translated_msg}), 400

    players[player_id] = {'game_id': game_id, 'name': player_name}

    activity_log.info(f"Player {player_id}({player_name}) connected to game {game_id}")
    return jsonify({
        'success': True,
        'player_id': player_id,
        'game_state': game.get_state()
    })

@app.route('/api/reload_lobbies', methods=['GET'])
def reload_lobbies():
    #print(players)
    #print(games)
    
    games_to_send = {}

    for game in games:
        #print(games[game].players)

        player_count = 0

        for player in games[game].players:
            if games[game].players[player]["connected"]:
                player_count += 1

        games_to_send.update({game: player_count})

    return jsonify({"lobbies": games_to_send})

@app.route('/api/heartbeat', methods=['POST'])
def heartbeat():
    data = request.json
    game_id = data['game_id']
    player_id = data['player_id']

    if game_id not in games:
        return jsonify({'success': False}), 404

    game = games[game_id]
    if player_id in game.players:
        game.players[player_id]['connected'] = True
        game.last_heartbeat[player_id] = time.monotonic()

    return jsonify({'success': True})

@app.route('/api/start_game', methods=['POST'])
def start_game():
    data = request.json
    game_id = data['game_id']

    game = games[game_id]
    if len(game.players) < 3:
        return jsonify({'success': False, 'message': 'Need 3 players to start'}), 400

    game.status = 'bidding'
    game.deal_cards()
    game.current_player = list(game.players.keys())[0]

    return jsonify({'success': True, 'game_state': game.get_state()})

@app.route('/api/disconnect', methods=['POST'])
def disconnect():
    game_id = request.form.get('game_id') or (request.json.get('game_id') if request.json else None)
    player_id = request.form.get('player_id') or (request.json.get('player_id') if request.json else None)

    if not game_id or not player_id:
        return jsonify({'success': False}), 400

    if game_id not in games or player_id not in players:
        return jsonify({'success': False}), 404

    game = games[game_id]
    if player_id in game.players:
        game.disconnect_player(player_id)

    if player_id in players:
        del players[player_id]

    activity_log.info(f"Player {player_id} disconnected from game {game_id}")

    # Check if all players are disconnected, and delete the game if so
    all_disconnected = all(not player['connected'] for player in game.players.values())
    if all_disconnected:
        del games[game_id]
        activity_log.info(f"Killed game {game_id}, all players disconnected")

    return jsonify({'success': True})

@app.route('/api/game_state/<game_id>')
def get_game_state(game_id):
    if game_id not in games:
        return jsonify({'error': 'Game not found'}), 404

    return jsonify(games[game_id].get_state())

@app.route('/api/player_hand/<game_id>/<player_id>')
def get_player_hand(game_id, player_id):
    if game_id not in games:
        return jsonify({'error': 'Game not found'}), 404

    game = games[game_id]
    if player_id not in game.players:
        return jsonify({'error': 'Player not found'}), 404

    hand = game.players[player_id]['hand']
    # Sort cards by rank value
    sorted_hand = sorted(hand, key=lambda card: card.get_rank_value())
    return jsonify({'hand': [card.to_dict() for card in sorted_hand]})

@app.route('/api/restart_game', methods=['POST'])
def restart_game():
    data = request.json
    game_id = data['game_id']

    game = games[game_id]
    # Keep players and their scores, but reset game state
    game.status = 'bidding'

    if game.winner and game.winner in game.players:
        game.current_player = game.winner
    else:
        game.current_player = list(game.players.keys())[0]

    game.landlord = None
    game.landlord_caller = None
    game.landlord_cards = []
    game.bid_pool = 1
    game.take_count = 0
    game.passed_players = set()
    game.round_winner = None
    game.round_starter = None
    game.last_played = None
    game.last_combo_type = None
    game.last_combo_value = None
    game.last_combo_chain = None
    game.winner = None

    # Deal new cards
    game.deal_cards()

    return jsonify(game.get_state())

@app.route('/api/bid_landlord', methods=['POST'])
def bid_landlord():
    data = request.json
    game_id = data['game_id']
    player_id = data['player_id']
    action = data['action']  # 'call', 'take', or 'pass'

    game = games[game_id]
    success, error_msg = game.bid_landlord(player_id, action)

    if not success:
        return jsonify({'success': False, 'message': error_msg}), 400

    return jsonify(game.get_state())

@app.route('/api/play_cards', methods=['POST'])
def play_cards():
    data = request.json
    game_id = data['game_id']
    player_id = data['player_id']
    cards_data = data.get('cards', [])  # Empty means pass
    lang = data.get('lang', 'en')

    game = games[game_id]
    success, error_msg = game.play_cards(player_id, cards_data)

    if not success:
        translated_msg = translate_error(error_msg, lang)
        return jsonify({'success': False, 'message': translated_msg}), 400

    return jsonify(game.get_state())


def player_connection_gc():
    now = time.monotonic()
    game_timeout = 18000

    for game in list(games):
        if now - games[game].time_created > game_timeout:
            for player in games[game].players:
                del players[player]
                activity_log.warning(f"Player {player} was disconnected, game {game} hard timeout {game_timeout}s")
            del games[game]
            activity_log.warning(f"Killed game {game}, hard timeout {game_timeout}s")
            
            continue
        heartbeat_list = games[game].last_heartbeat
        for player in heartbeat_list:
            #print(player, heartbeat_list[player])
            if now - heartbeat_list[player] > 9 and games[game].players[player]["connected"]:
                #print(f"timeout {player}")
                games[game].disconnect_player(player)
                del players[player]
                activity_log.info(f"Player {player} was disconnected from game {game}, timeout")

                # Check if all players are disconnected, and delete the game if so
                all_disconnected = all(not player['connected'] for player in games[game].players.values())
                if all_disconnected:
                    #print(f"deleting {games[game]}")
                    del games[game]
                    activity_log.info(f"Killed game {game}, all players disconnected")
                    break
            if heartbeat_list[player] > 1789000000 and games[game].players[player]["connected"]:
                games[game].last_heartbeat[player] = time.monotonic()

def local_loop():
    while True:
        try:
            player_connection_gc()
        except Exception as e:
            print(e)
            traceback.print_exc()

        time.sleep(3)


if __name__ == '__main__':
    threading.Thread(
        target=local_loop,
        daemon=True
    ).start()

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    app.run(
        debug=True, 
        use_reloader=False, 
        host="0.0.0.0"
    )
