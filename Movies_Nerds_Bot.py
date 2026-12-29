import os
import sys
import io
import json
import asyncio
import requests
from dotenv import load_dotenv
from cryptography.fernet import Fernet
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, MessageHandler, filters, ContextTypes

if sys.stdout:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

load_dotenv()

api_key = os.getenv("TMDB_API_KEY")
telegram_token = os.getenv("TELEGRAM_TOKEN")
tmdb_base_url = 'https://api.themoviedb.org/3/movie/'
image_base_url = "https://image.tmdb.org/t/p/w500"
users_file = "users.json"
encrypted_users_file = "encrypted_users.json"

encryption_key = os.getenv("FERNET_KEY")
cipher_suite = Fernet(encryption_key.encode()) if encryption_key else Fernet(Fernet.generate_key())

def load_users():
    try:
        with open(users_file, "r", encoding="utf-8") as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def save_users(users):
    with open(users_file, "w", encoding="utf-8") as file:
        json.dump(users, file, indent=2)
    encrypted_data = cipher_suite.encrypt(json.dumps(users).encode("utf-8"))
    with open(encrypted_users_file, "wb") as enc_file:
        enc_file.write(encrypted_data)

def save_user(chat_id):
    users = load_users()
    if chat_id not in users:
        users.append(chat_id)
        save_users(users)

def get_movie_categories():
    return {
        "🎬 Populares": 'popular',
        "⭐ Mejor calificadas": 'top_rated',
        "🎥 Ahora en cartelera": 'now_playing',
        "🔜 Próximamente": 'upcoming'
    }

def get_movies_by_category(category, page=1):
    try:
        tmdb_url = f'{tmdb_base_url}{category}?page={page}&api_key={api_key}&language=es&region=AR'
        response = requests.get(tmdb_url, timeout=10)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        print(f"Error al obtener datos de TMDB: {e}")
        return {"results": []}

def get_movie_trailer(movie_id):
    try:
        tmdb_url = f'{tmdb_base_url}{movie_id}/videos?api_key={api_key}&language=es'
        response = requests.get(tmdb_url, timeout=10)
        response.raise_for_status()
        json_data = response.json()
        return f'https://www.youtube.com/watch?v={json_data["results"][0]["key"]}' if json_data.get("results") else "No disponible"
    except requests.exceptions.RequestException as e:
        print(f"Error al obtener enlace de avance para {movie_id}: {e}")
        return "No disponible"

def create_category_keyboard():
    keyboard = [[InlineKeyboardButton(cat, callback_data=key)] for cat, key in get_movie_categories().items()]
    return InlineKeyboardMarkup(keyboard)

def create_pagination_keyboard(page, total_pages):
    keyboard = []
    if page > 1:
        keyboard.append([InlineKeyboardButton("⬅️ Página Anterior", callback_data=f"page_{page-1}")])
    if page < total_pages:
        keyboard.append([InlineKeyboardButton("➡️ Página Siguiente", callback_data=f"page_{page+1}")])
    keyboard.append([InlineKeyboardButton(f"Página {page}/{total_pages}", callback_data="none")])
    keyboard.append([InlineKeyboardButton("🏠 Volver al menú principal", callback_data="menu")])
    return InlineKeyboardMarkup(keyboard)

async def send_category_menu(chat_id, context: ContextTypes.DEFAULT_TYPE):
    message = "🎞️ <b>Selecciona una categoría para obtener películas:</b>"
    keyboard = create_category_keyboard()
    await context.bot.send_message(chat_id=chat_id, text=message, reply_markup=keyboard, parse_mode="HTML")

async def send_movies_to_telegram(movies, chat_id, context: ContextTypes.DEFAULT_TYPE, page=1):
    total_pages = len(movies) // 10 + (1 if len(movies) % 10 > 0 else 0)
    start, end = (page - 1) * 10, page * 10
    for movie in movies[start:end]:
        title = movie.get('title', 'Sin título').replace('<', '&lt;').replace('>', '&gt;')
        votes = movie.get('vote_average', 'N/A')
        description = (movie.get('overview') or 'Sin sinopsis disponible.').replace('<', '&lt;').replace('>', '&gt;')
        poster_path = movie.get('poster_path')
        trailer_url = get_movie_trailer(movie['id'])

        message = (
            f"<b>🎬 Título:</b> {title}\n"
            f"⭐ <b>Votos:</b> {votes}\n"
            f"📖 <b>Sinopsis:</b> {description}\n"
            f"🎥 <b>Tráiler:</b> {trailer_url}"
        )

        if poster_path and len(message) <= 1024:
            await context.bot.send_photo(chat_id=chat_id, photo=image_base_url + poster_path, caption=message, parse_mode="HTML")
        else:
            await context.bot.send_message(chat_id=chat_id, text=message, parse_mode="HTML")

        await asyncio.sleep(1.5)

    keyboard = create_pagination_keyboard(page, total_pages)
    await context.bot.send_message(chat_id=chat_id, text="Navega entre las páginas o vuelve al menú principal.", reply_markup=keyboard)

async def handle_user_response(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    category = query.data
    chat_id = query.message.chat_id
    user_data = context.user_data

    if category == "none":
        return

    if category == "menu":
        await send_category_menu(chat_id, context)
        user_data['category'] = None
        user_data['page'] = 1
        return

    if category in ['popular', 'top_rated', 'now_playing', 'upcoming']:
        user_data['category'] = category
        user_data['page'] = 1
        movies_data = get_movies_by_category(category, 1)
        if movies_data.get('results'):
            await send_movies_to_telegram(movies_data['results'], chat_id, context, page=1)
        else:
            await query.message.reply_text('❌ No se encontraron resultados en esta categoría.')
        return

    if category.startswith("page_"):
        page = int(category.split("_")[1])
        category_name = user_data.get('category')
        if category_name:
            movies_data = get_movies_by_category(category_name, page)
            if movies_data.get('results'):
                await send_movies_to_telegram(movies_data['results'], chat_id, context, page)
            else:
                await query.message.reply_text('❌ No se encontraron resultados en esta categoría.')
        else:
            await query.message.reply_text('❌ No se ha seleccionado una categoría.')
        return

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    chat_id = update.message.chat.id
    save_user(chat_id)
    await send_category_menu(chat_id, context)

def main():
    if not telegram_token or not api_key:
        print("ERROR: Faltan TELEGRAM_TOKEN o TMDB_API_KEY en el archivo .env")
        input("Presiona Enter para salir...")
        return

    print("Bot iniciado correctamente. Esperando mensajes...")
    application = Application.builder().token(telegram_token).build()
    application.add_handler(MessageHandler(filters.TEXT | filters.COMMAND | filters.PHOTO | filters.VIDEO | filters.AUDIO, start))
    application.add_handler(CallbackQueryHandler(handle_user_response))
    application.run_polling()

if __name__ == "__main__":
    main()
