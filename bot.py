import discord
from discord import app_commands
from discord.ext import commands
import json
import os

from flask import Flask
from threading import Thread

# ============================================================
# SETUP
# ============================================================

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

DATA_FILE = "data.json"

DEFAULT_DATA = {
    "events": [],
    "ranks": {},
    "rank_order": [],
    "progress": {},
    "admin_role_ids": []
}


def load_data():
    if not os.path.exists(DATA_FILE):
        return json.loads(json.dumps(DEFAULT_DATA))
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    for key, value in DEFAULT_DATA.items():
        if key not in data:
            data[key] = value
    return data


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)


def new_rank_entry():
    return {
        "role_id": None,
        "permissions": {
            "join": [],
            "host": [],
            "cohost": [],
            "supervisor": []
        },
        "requirements": {
            "events": {},
            "minutes": 0,
            "vote_required": False,
            "vote_channel_id": None,
            "voter_role_ids": [],
            "promotion_message_enabled": False,
            "promotion_channel_id": None,
            "promotion_message_text": "Congratulations {user}, you have been promoted to {rank}! 🎉"
        }
    }


def get_progress(data, user_id):
    uid = str(user_id)
    if uid not in data["progress"]:
        data["progress"][uid] = {"events": {}, "minutes": 0}
    if "minutes" not in data["progress"][uid]:
        data["progress"][uid]["minutes"] = 0
    return data["progress"][uid]


def get_current_rank(data, member: discord.Member):
    """Findet den höchsten Rang, dessen Rolle das Mitglied besitzt."""
    member_role_ids = {r.id for r in member.roles}
    current = None
    for rank_name in data["rank_order"]:
        rank = data["ranks"].get(rank_name)
        if rank and rank["role_id"] in member_role_ids:
            current = rank_name
    return current


def get_next_rank(data, current_rank_name):
    order = data["rank_order"]
    if current_rank_name is None:
        return None
    try:
        idx = order.index(current_rank_name)
    except ValueError:
        return None
    if idx + 1 < len(order):
        return order[idx + 1]
    return None


def check_requirements(data, user_id, rank_name):
    """Gibt (erfuellt: bool, fehlende_liste: list[str]) zurueck."""
    rank = data["ranks"][rank_name]
    reqs = rank["requirements"]
    progress = get_progress(data, user_id)
    missing = []

    for event_name, needed in reqs["events"].items():
        have = progress["events"].get(event_name, 0)
        if have < needed:
            missing.append(f"{event_name}: {have}/{needed}")

    if progress.get("minutes", 0) < reqs["minutes"]:
        missing.append(f"On-Duty Minutes: {progress.get('minutes', 0)}/{reqs['minutes']}")

    return (len(missing) == 0), missing


def is_bot_admin(interaction: discord.Interaction) -> bool:
    if interaction.user.guild_permissions.administrator:
        return True
    data = load_data()
    member_role_ids = {r.id for r in interaction.user.roles}
    return bool(member_role_ids & set(data["admin_role_ids"]))


# ============================================================
# BASE VIEW WITH PERMISSION CHECK
# ============================================================

class AdminBaseView(discord.ui.View):
    """Basisklasse fuer alle Settings-Views. Da die Nachrichten oeffentlich
    sichtbar sind, muss hier bei jeder Interaktion erneut geprueft werden,
    ob die klickende Person berechtigt ist."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if is_bot_admin(interaction):
            return True
        await interaction.response.send_message(
            "You don't have permission to use this menu.", ephemeral=True
        )
        return False


# ============================================================
# MODALS
# ============================================================

class AddEventModal(discord.ui.Modal, title="Add Event"):
    name = discord.ui.TextInput(label="Event name", placeholder="e.g. Conduct Training", max_length=100)

    async def on_submit(self, interaction: discord.Interaction):
        data = load_data()
        if self.name.value in data["events"]:
            await interaction.response.send_message("This event already exists.", ephemeral=True)
            return
        data["events"].append(self.name.value)
        save_data(data)
        await interaction.response.send_message(f"Event **{self.name.value}** added.", ephemeral=False)


class AddRankModal(discord.ui.Modal, title="Add Rank"):
    name = discord.ui.TextInput(label="Rank name", placeholder="e.g. Cadet", max_length=100)

    async def on_submit(self, interaction: discord.Interaction):
        data = load_data()
        if self.name.value in data["ranks"]:
            await interaction.response.send_message("This rank already exists.", ephemeral=True)
            return
        data["ranks"][self.name.value] = new_rank_entry()
        data["rank_order"].append(self.name.value)
        save_data(data)
        await interaction.response.send_message(
            f"Rank **{self.name.value}** added at the top of the hierarchy (position {len(data['rank_order'])}).",
            ephemeral=False
        )


class EventCountModal(discord.ui.Modal, title="Set Required Amount"):
    def __init__(self, rank_name, event_name):
        super().__init__()
        self.rank_name = rank_name
        self.event_name = event_name
        self.amount = discord.ui.TextInput(label=f"Required amount of '{event_name}'", placeholder="e.g. 10")
        self.add_item(self.amount)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            value = int(self.amount.value)
        except ValueError:
            await interaction.response.send_message("Please enter a whole number.", ephemeral=True)
            return
        data = load_data()
        data["ranks"][self.rank_name]["requirements"]["events"][self.event_name] = value
        save_data(data)
        await interaction.response.send_message(
            f"Requirement set: **{self.event_name}** x{value} for rank **{self.rank_name}**.", ephemeral=False
        )


class MinutesModal(discord.ui.Modal, title="Set Required On-Duty Minutes"):
    def __init__(self, rank_name):
        super().__init__()
        self.rank_name = rank_name
        self.minutes = discord.ui.TextInput(label="Required on-duty minutes", placeholder="e.g. 600")
        self.add_item(self.minutes)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            value = int(self.minutes.value)
        except ValueError:
            await interaction.response.send_message("Please enter a whole number.", ephemeral=True)
            return
        data = load_data()
        data["ranks"][self.rank_name]["requirements"]["minutes"] = value
        save_data(data)
        await interaction.response.send_message(
            f"Required on-duty minutes for **{self.rank_name}** set to {value}.", ephemeral=False
        )


class PromotionMessageModal(discord.ui.Modal, title="Set Promotion Message"):
    def __init__(self, rank_name):
        super().__init__()
        self.rank_name = rank_name
        current = load_data()["ranks"][rank_name]["requirements"]["promotion_message_text"]
        self.text = discord.ui.TextInput(
            label="Message (use {user} and {rank})",
            style=discord.TextStyle.paragraph,
            default=current,
            max_length=500
        )
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        data = load_data()
        data["ranks"][self.rank_name]["requirements"]["promotion_message_text"] = self.text.value
        save_data(data)
        await interaction.response.send_message("Promotion message updated.", ephemeral=False)


# ============================================================
# EVENTS MENU
# ============================================================

class RemoveEventSelect(discord.ui.Select):
    def __init__(self, data):
        options = [discord.SelectOption(label=e) for e in data["events"]] or \
            [discord.SelectOption(label="No events yet", value="none")]
        super().__init__(placeholder="Select an event to remove", options=options)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            await interaction.response.send_message("There is nothing to remove.", ephemeral=True)
            return
        data = load_data()
        if self.values[0] in data["events"]:
            data["events"].remove(self.values[0])
            save_data(data)
        await interaction.response.send_message(f"Event **{self.values[0]}** removed.", ephemeral=False)


class RemoveEventView(AdminBaseView):
    def __init__(self, data):
        super().__init__(timeout=120)
        self.add_item(RemoveEventSelect(data))


class EventsMenuView(AdminBaseView):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Add Event", style=discord.ButtonStyle.success, row=0)
    async def add_event(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddEventModal())

    @discord.ui.button(label="Remove Event", style=discord.ButtonStyle.danger, row=0)
    async def remove_event(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        await interaction.response.send_message(
            "Choose an event to remove:", view=RemoveEventView(data), ephemeral=False
        )

    @discord.ui.button(label="List Events", style=discord.ButtonStyle.secondary, row=0)
    async def list_events(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        if not data["events"]:
            text = "No events configured yet."
        else:
            text = "**Events:**\n" + "\n".join(f"- {e}" for e in data["events"])
        await interaction.response.send_message(text, ephemeral=False)

    @discord.ui.button(label="⬅ Back", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="**Settings Menu**", view=MainMenuView())


# ============================================================
# RANK EDIT MENU
# ============================================================

class EventMultiSelect(discord.ui.Select):
    """Mehrfachauswahl von Events fuer eine bestimmte Berechtigung (join/host/cohost/supervisor)."""

    def __init__(self, data, rank_name, permission_key, label_text):
        self.rank_name = rank_name
        self.permission_key = permission_key
        events = data["events"]
        options = [discord.SelectOption(label=e) for e in events] or \
            [discord.SelectOption(label="No events yet", value="none")]
        max_vals = len(events) if events else 1
        super().__init__(
            placeholder=label_text,
            options=options,
            min_values=0,
            max_values=max_vals
        )

    async def callback(self, interaction: discord.Interaction):
        if "none" in self.values:
            await interaction.response.send_message("There are no events to select yet.", ephemeral=True)
            return
        data = load_data()
        data["ranks"][self.rank_name]["permissions"][self.permission_key] = self.values
        save_data(data)
        await interaction.response.send_message(
            f"Updated **{self.permission_key}** events for **{self.rank_name}**: {', '.join(self.values) or 'none'}",
            ephemeral=False
        )


class PermissionSelectView(AdminBaseView):
    def __init__(self, data, rank_name, permission_key, label_text):
        super().__init__(timeout=180)
        self.add_item(EventMultiSelect(data, rank_name, permission_key, label_text))


class RankRoleSelect(discord.ui.RoleSelect):
    def __init__(self, rank_name):
        self.rank_name = rank_name
        super().__init__(placeholder="Select the Discord role for this rank", min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        data["ranks"][self.rank_name]["role_id"] = self.values[0].id
        save_data(data)
        await interaction.response.send_message(
            f"Role for **{self.rank_name}** set to {self.values[0].mention}.", ephemeral=False
        )


class RankRoleView(AdminBaseView):
    def __init__(self, rank_name):
        super().__init__(timeout=180)
        self.add_item(RankRoleSelect(rank_name))


class EventRequirementSelect(discord.ui.Select):
    def __init__(self, data, rank_name):
        self.rank_name = rank_name
        events = data["events"]
        options = [discord.SelectOption(label=e) for e in events] or \
            [discord.SelectOption(label="No events yet", value="none")]
        super().__init__(placeholder="Choose an event to set its required amount", options=options)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            await interaction.response.send_message("There are no events yet. Add one first.", ephemeral=True)
            return
        await interaction.response.send_modal(EventCountModal(self.rank_name, self.values[0]))


class EventRequirementView(AdminBaseView):
    def __init__(self, data, rank_name):
        super().__init__(timeout=180)
        self.add_item(EventRequirementSelect(data, rank_name))


class VoterRoleSelect(discord.ui.RoleSelect):
    def __init__(self, rank_name):
        self.rank_name = rank_name
        super().__init__(placeholder="Select roles allowed to vote", min_values=1, max_values=10)

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        data["ranks"][self.rank_name]["requirements"]["voter_role_ids"] = [r.id for r in self.values]
        save_data(data)
        names = ", ".join(r.mention for r in self.values)
        await interaction.response.send_message(f"Voter roles set: {names}", ephemeral=False)


class VoterRoleView(AdminBaseView):
    def __init__(self, rank_name):
        super().__init__(timeout=180)
        self.add_item(VoterRoleSelect(rank_name))


class VoteChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, rank_name):
        self.rank_name = rank_name
        super().__init__(placeholder="Select the vote channel",
                          channel_types=[discord.ChannelType.text], min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        data["ranks"][self.rank_name]["requirements"]["vote_channel_id"] = self.values[0].id
        save_data(data)
        await interaction.response.send_message(f"Vote channel set to {self.values[0].mention}.", ephemeral=False)


class VoteChannelView(AdminBaseView):
    def __init__(self, rank_name):
        super().__init__(timeout=180)
        self.add_item(VoteChannelSelect(rank_name))


class PromotionChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, rank_name):
        self.rank_name = rank_name
        super().__init__(placeholder="Select the promotion announcement channel",
                          channel_types=[discord.ChannelType.text], min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        data["ranks"][self.rank_name]["requirements"]["promotion_channel_id"] = self.values[0].id
        save_data(data)
        await interaction.response.send_message(f"Promotion channel set to {self.values[0].mention}.", ephemeral=False)


class PromotionChannelView(AdminBaseView):
    def __init__(self, rank_name):
        super().__init__(timeout=180)
        self.add_item(PromotionChannelSelect(rank_name))


class RequirementsView(AdminBaseView):
    def __init__(self, rank_name):
        super().__init__(timeout=180)
        self.rank_name = rank_name

    @discord.ui.button(label="Set Event Requirement", style=discord.ButtonStyle.primary, row=0)
    async def set_event_req(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        await interaction.response.send_message(
            "Choose an event:", view=EventRequirementView(data, self.rank_name), ephemeral=False
        )

    @discord.ui.button(label="Set Required Minutes", style=discord.ButtonStyle.primary, row=0)
    async def set_minutes(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MinutesModal(self.rank_name))

    @discord.ui.button(label="Toggle Vote Required", style=discord.ButtonStyle.secondary, row=1)
    async def toggle_vote(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        reqs = data["ranks"][self.rank_name]["requirements"]
        reqs["vote_required"] = not reqs["vote_required"]
        save_data(data)
        await interaction.response.send_message(
            f"Vote required is now **{reqs['vote_required']}**.", ephemeral=False
        )

    @discord.ui.button(label="Set Vote Channel", style=discord.ButtonStyle.secondary, row=1)
    async def set_vote_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose the vote channel:", view=VoteChannelView(self.rank_name), ephemeral=False
        )

    @discord.ui.button(label="Set Voter Roles", style=discord.ButtonStyle.secondary, row=1)
    async def set_voter_roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose which roles are allowed to vote:", view=VoterRoleView(self.rank_name), ephemeral=False
        )

    @discord.ui.button(label="Toggle Promotion Message", style=discord.ButtonStyle.secondary, row=2)
    async def toggle_promo(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        reqs = data["ranks"][self.rank_name]["requirements"]
        reqs["promotion_message_enabled"] = not reqs["promotion_message_enabled"]
        save_data(data)
        await interaction.response.send_message(
            f"Promotion message enabled is now **{reqs['promotion_message_enabled']}**.", ephemeral=False
        )

    @discord.ui.button(label="Set Promotion Channel", style=discord.ButtonStyle.secondary, row=2)
    async def set_promo_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose the promotion announcement channel:", view=PromotionChannelView(self.rank_name), ephemeral=False
        )

    @discord.ui.button(label="Set Promotion Message Text", style=discord.ButtonStyle.secondary, row=2)
    async def set_promo_text(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PromotionMessageModal(self.rank_name))

    @discord.ui.button(label="Show Requirements", style=discord.ButtonStyle.success, row=3)
    async def show_reqs(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        reqs = data["ranks"][self.rank_name]["requirements"]
        lines = [f"**Requirements for {self.rank_name}:**"]
        if reqs["events"]:
            for ev, amt in reqs["events"].items():
                lines.append(f"- {ev}: {amt}")
        else:
            lines.append("- No event requirements set")
        lines.append(f"- On-duty minutes: {reqs['minutes']}")
        lines.append(f"- Vote required: {reqs['vote_required']}")
        lines.append(f"- Promotion message enabled: {reqs['promotion_message_enabled']}")
        await interaction.response.send_message("\n".join(lines), ephemeral=False)

    @discord.ui.button(label="⬅ Back", style=discord.ButtonStyle.secondary, row=4)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content=f"**Editing rank: {self.rank_name}**", view=RankEditView(self.rank_name)
        )


class RankEditView(AdminBaseView):
    def __init__(self, rank_name):
        super().__init__(timeout=180)
        self.rank_name = rank_name

    @discord.ui.button(label="Set Role", style=discord.ButtonStyle.primary, row=0)
    async def set_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose the Discord role for this rank:", view=RankRoleView(self.rank_name), ephemeral=False
        )

    @discord.ui.button(label="Set Joinable Events", style=discord.ButtonStyle.secondary, row=0)
    async def set_join(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        await interaction.response.send_message(
            "Choose events this rank can join:",
            view=PermissionSelectView(data, self.rank_name, "join", "Select joinable events"),
            ephemeral=False
        )

    @discord.ui.button(label="Set Host Events", style=discord.ButtonStyle.secondary, row=1)
    async def set_host(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        await interaction.response.send_message(
            "Choose events this rank can host:",
            view=PermissionSelectView(data, self.rank_name, "host", "Select hostable events"),
            ephemeral=False
        )

    @discord.ui.button(label="Set Co-Host Events", style=discord.ButtonStyle.secondary, row=1)
    async def set_cohost(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        await interaction.response.send_message(
            "Choose events this rank can co-host:",
            view=PermissionSelectView(data, self.rank_name, "cohost", "Select co-hostable events"),
            ephemeral=False
        )

    @discord.ui.button(label="Set Supervisor Events", style=discord.ButtonStyle.secondary, row=2)
    async def set_supervisor(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        await interaction.response.send_message(
            "Choose events this rank can supervise:",
            view=PermissionSelectView(data, self.rank_name, "supervisor", "Select supervisable events"),
            ephemeral=False
        )

    @discord.ui.button(label="Requirements", style=discord.ButtonStyle.success, row=2)
    async def requirements(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content=f"**Requirements for: {self.rank_name}**", view=RequirementsView(self.rank_name)
        )

    @discord.ui.button(label="⬅ Back", style=discord.ButtonStyle.secondary, row=3)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="**Settings Menu**", view=MainMenuView())


class SelectRankToEditSelect(discord.ui.Select):
    def __init__(self, data):
        options = [discord.SelectOption(label=r) for r in data["rank_order"]] or \
            [discord.SelectOption(label="No ranks yet", value="none")]
        super().__init__(placeholder="Choose a rank to edit", options=options)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            await interaction.response.send_message("There are no ranks yet. Add one first.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"**Editing rank: {self.values[0]}**", view=RankEditView(self.values[0]), ephemeral=False
        )


class SelectRankToEditView(AdminBaseView):
    def __init__(self, data):
        super().__init__(timeout=180)
        self.add_item(SelectRankToEditSelect(data))


# ---- Reorder ranks ----

class ReorderSelect(discord.ui.Select):
    def __init__(self, data):
        options = [
            discord.SelectOption(label=f"{i + 1}. {r}", value=r)
            for i, r in enumerate(data["rank_order"])
        ] or [discord.SelectOption(label="No ranks yet", value="none")]
        super().__init__(placeholder="Choose a rank to move", options=options)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            await interaction.response.send_message("There are no ranks yet.", ephemeral=True)
            return
        view: ReorderView = self.view
        view.selected_rank = self.values[0]
        await interaction.response.send_message(f"Selected **{self.values[0]}**. Now use Move Up / Move Down.",
                                                  ephemeral=False)


class ReorderView(AdminBaseView):
    def __init__(self, data):
        super().__init__(timeout=180)
        self.selected_rank = None
        self.add_item(ReorderSelect(data))

    @discord.ui.button(label="Move Up", style=discord.ButtonStyle.primary, row=1)
    async def move_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_rank:
            await interaction.response.send_message("Select a rank first.", ephemeral=True)
            return
        data = load_data()
        order = data["rank_order"]
        idx = order.index(self.selected_rank)
        if idx == 0:
            await interaction.response.send_message("Already at the top.", ephemeral=True)
            return
        order[idx - 1], order[idx] = order[idx], order[idx - 1]
        save_data(data)
        await interaction.response.send_message(f"Moved **{self.selected_rank}** up.", ephemeral=False)

    @discord.ui.button(label="Move Down", style=discord.ButtonStyle.primary, row=1)
    async def move_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_rank:
            await interaction.response.send_message("Select a rank first.", ephemeral=True)
            return
        data = load_data()
        order = data["rank_order"]
        idx = order.index(self.selected_rank)
        if idx == len(order) - 1:
            await interaction.response.send_message("Already at the bottom.", ephemeral=True)
            return
        order[idx + 1], order[idx] = order[idx], order[idx + 1]
        save_data(data)
        await interaction.response.send_message(f"Moved **{self.selected_rank}** down.", ephemeral=False)


class RanksMenuView(AdminBaseView):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Add Rank", style=discord.ButtonStyle.success, row=0)
    async def add_rank(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddRankModal())

    @discord.ui.button(label="Edit Rank", style=discord.ButtonStyle.primary, row=0)
    async def edit_rank(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        await interaction.response.send_message(
            "Choose a rank:", view=SelectRankToEditView(data), ephemeral=False
        )

    @discord.ui.button(label="Reorder Ranks", style=discord.ButtonStyle.secondary, row=0)
    async def reorder(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_data()
        order_text = "\n".join(f"{i + 1}. {r}" for i, r in enumerate(data["rank_order"])) or "No ranks yet."
        await interaction.response.send_message(
            f"**Current order (lowest to highest):**\n{order_text}",
            view=ReorderView(data), ephemeral=False
        )

    @discord.ui.button(label="⬅ Back", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="**Settings Menu**", view=MainMenuView())


# ============================================================
# BOT ADMINS MENU
# ============================================================

class AdminRoleSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Select roles that may use the bot's admin functions",
                          min_values=0, max_values=10)

    async def callback(self, interaction: discord.Interaction):
        data = load_data()
        data["admin_role_ids"] = [r.id for r in self.values]
        save_data(data)
        names = ", ".join(r.mention for r in self.values) or "none"
        await interaction.response.send_message(f"Bot admin roles set to: {names}", ephemeral=False)


class AdminRoleView(AdminBaseView):
    def __init__(self):
        super().__init__(timeout=180)
        self.add_item(AdminRoleSelect())


# ============================================================
# MAIN MENU
# ============================================================

class MainMenuView(AdminBaseView):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Manage Events", style=discord.ButtonStyle.primary, row=0)
    async def manage_events(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="**Events Menu**", view=EventsMenuView())

    @discord.ui.button(label="Manage Ranks", style=discord.ButtonStyle.primary, row=0)
    async def manage_ranks(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="**Ranks Menu**", view=RanksMenuView())

    @discord.ui.button(label="Manage Bot Admins", style=discord.ButtonStyle.secondary, row=0)
    async def manage_admins(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose which roles are allowed to use the bot's admin functions "
            "(Server Administrators always have access):",
            view=AdminRoleView(), ephemeral=False
        )


# ============================================================
# VOTE SYSTEM
# ============================================================

active_votes = {}  # message_id -> dict with vote info


class VoteView(discord.ui.View):
    def __init__(self, message_id):
        super().__init__(timeout=None)
        self.message_id = message_id

    async def handle_vote(self, interaction: discord.Interaction, choice: str):
        vote = active_votes.get(self.message_id)
        if vote is None or vote["decided"]:
            await interaction.response.send_message("This vote has already ended.", ephemeral=True)
            return

        voter_roles = set(vote["voter_role_ids"])
        member_role_ids = {r.id for r in interaction.user.roles}
        if not (voter_roles & member_role_ids):
            await interaction.response.send_message("You are not allowed to vote on this.", ephemeral=True)
            return

        vote["yes"].discard(interaction.user.id)
        vote["no"].discard(interaction.user.id)
        if choice == "yes":
            vote["yes"].add(interaction.user.id)
        else:
            vote["no"].add(interaction.user.id)

        await interaction.response.send_message(f"Your vote ({choice}) has been recorded.", ephemeral=True)

        threshold = vote["threshold"]
        if len(vote["yes"]) >= threshold:
            await finish_vote(interaction.client, self.message_id, approved=True)
        elif len(vote["no"]) >= threshold:
            await finish_vote(interaction.client, self.message_id, approved=False)

    @discord.ui.button(label="✅ Yes", style=discord.ButtonStyle.success, custom_id="vote_yes")
    async def yes_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_vote(interaction, "yes")

    @discord.ui.button(label="❌ No", style=discord.ButtonStyle.danger, custom_id="vote_no")
    async def no_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_vote(interaction, "no")


async def finish_vote(client, message_id, approved):
    vote = active_votes.get(message_id)
    if vote is None or vote["decided"]:
        return
    vote["decided"] = True

    guild = client.get_guild(vote["guild_id"])
    channel = guild.get_channel(vote["channel_id"])
    try:
        message = await channel.fetch_message(message_id)
        view = VoteView(message_id)
        for child in view.children:
            child.disabled = True
        result_text = "✅ **Vote passed.**" if approved else "❌ **Vote failed.**"
        await message.edit(content=f"{message.content}\n\n{result_text}", view=view)
    except Exception:
        pass

    member = guild.get_member(vote["user_id"])
    data = load_data()
    if approved and member:
        await promote_member(client, guild, data, member, vote["current_rank"], vote["next_rank"])
    elif channel:
        await channel.send(f"{member.mention if member else 'The user'}'s rank up request to "
                            f"**{vote['next_rank']}** was denied by vote.")


async def promote_member(client, guild, data, member, current_rank, next_rank_name):
    old_rank = data["ranks"].get(current_rank)
    new_rank = data["ranks"][next_rank_name]

    if old_rank and old_rank["role_id"]:
        old_role = guild.get_role(old_rank["role_id"])
        if old_role and old_role in member.roles:
            await member.remove_roles(old_role)

    if new_rank["role_id"]:
        new_role = guild.get_role(new_rank["role_id"])
        if new_role:
            await member.add_roles(new_role)

    reqs = new_rank["requirements"]
    if reqs["promotion_message_enabled"] and reqs["promotion_channel_id"]:
        channel = guild.get_channel(reqs["promotion_channel_id"])
        if channel:
            text = reqs["promotion_message_text"].replace("{user}", member.mention).replace("{rank}", next_rank_name)
            await channel.send(text)


# ============================================================
# SLASH COMMANDS
# ============================================================

@bot.tree.command(name="settings", description="Open the bot configuration menu (admin only)")
async def settings(interaction: discord.Interaction):
    if not is_bot_admin(interaction):
        await interaction.response.send_message("You need permission to use this.", ephemeral=True)
        return
    await interaction.response.send_message("**Settings Menu**", view=MainMenuView(), ephemeral=False)


@bot.tree.command(name="add_event_progress", description="Add completed events to a member's progress (admin only)")
@app_commands.describe(member="The member", event="The event name", amount="How many to add")
async def add_event_progress(interaction: discord.Interaction, member: discord.Member, event: str, amount: int):
    if not is_bot_admin(interaction):
        await interaction.response.send_message("You need permission to use this.", ephemeral=True)
        return
    data = load_data()
    if event not in data["events"]:
        await interaction.response.send_message(f"Unknown event: {event}", ephemeral=True)
        return
    progress = get_progress(data, member.id)
    progress["events"][event] = progress["events"].get(event, 0) + amount
    save_data(data)
    await interaction.response.send_message(
        f"{member.mention} now has {progress['events'][event]}x **{event}**.", ephemeral=False
    )


@bot.tree.command(name="add_time", description="Add on-duty minutes to a member (admin only)")
@app_commands.describe(member="The member", minutes="Minutes to add")
async def add_time(interaction: discord.Interaction, member: discord.Member, minutes: int):
    if not is_bot_admin(interaction):
        await interaction.response.send_message("You need permission to use this.", ephemeral=True)
        return
    data = load_data()
    progress = get_progress(data, member.id)
    progress["minutes"] = progress.get("minutes", 0) + minutes
    save_data(data)
    await interaction.response.send_message(
        f"{member.mention} now has {progress['minutes']} on-duty minutes.", ephemeral=False
    )


@bot.tree.command(name="remove_time", description="Remove on-duty minutes from a member (admin only)")
@app_commands.describe(member="The member", minutes="Minutes to remove")
async def remove_time(interaction: discord.Interaction, member: discord.Member, minutes: int):
    if not is_bot_admin(interaction):
        await interaction.response.send_message("You need permission to use this.", ephemeral=True)
        return
    data = load_data()
    progress = get_progress(data, member.id)
    progress["minutes"] = max(0, progress.get("minutes", 0) - minutes)
    save_data(data)
    await interaction.response.send_message(
        f"{member.mention} now has {progress['minutes']} on-duty minutes.", ephemeral=False
    )


@bot.tree.command(name="view_progress", description="View a member's progress")
@app_commands.describe(member="The member to check (leave empty for yourself)")
async def view_progress(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    data = load_data()
    progress = get_progress(data, member.id)
    current_rank = get_current_rank(data, member) or "None"
    next_rank = get_next_rank(data, get_current_rank(data, member))

    lines = [f"**Progress for {member.display_name}**", f"Current rank: {current_rank}", ""]
    if progress["events"]:
        for ev, amt in progress["events"].items():
            lines.append(f"- {ev}: {amt}")
    else:
        lines.append("- No event progress yet")
    lines.append(f"On-duty minutes: {progress.get('minutes', 0)}")

    if next_rank:
        met, missing = check_requirements(data, member.id, next_rank)
        lines.append(f"\n**Next rank: {next_rank}**")
        lines.append("Ready to rank up!" if met else "Missing: " + ", ".join(missing))
    else:
        lines.append("\nNo further rank configured, or current rank not recognized.")

    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@bot.tree.command(name="rank_up_request", description="Request a promotion to the next rank")
async def rank_up_request(interaction: discord.Interaction):
    data = load_data()
    member = interaction.user
    current_rank = get_current_rank(data, member)

    if current_rank is None:
        await interaction.response.send_message(
            "You don't currently have a recognized rank role.", ephemeral=True
        )
        return

    next_rank_name = get_next_rank(data, current_rank)
    if next_rank_name is None:
        await interaction.response.send_message("You are already at the highest rank.", ephemeral=True)
        return

    met, missing = check_requirements(data, member.id, next_rank_name)
    if not met:
        await interaction.response.send_message(
            "You don't meet the requirements yet:\n" + "\n".join(f"- {m}" for m in missing), ephemeral=True
        )
        return

    next_rank = data["ranks"][next_rank_name]
    reqs = next_rank["requirements"]

    if not reqs["vote_required"]:
        await promote_member(bot, interaction.guild, data, member, current_rank, next_rank_name)
        await interaction.response.send_message(
            f"Congratulations, you have been promoted to **{next_rank_name}**! 🎉", ephemeral=False
        )
        return

    if not reqs["vote_channel_id"] or not reqs["voter_role_ids"]:
        await interaction.response.send_message(
            "A vote is required for this rank, but the vote channel or voter roles are not configured yet. "
            "Please contact an admin.", ephemeral=True
        )
        return

    channel = interaction.guild.get_channel(reqs["vote_channel_id"])
    if channel is None:
        await interaction.response.send_message("The configured vote channel could not be found.", ephemeral=True)
        return

    eligible_count = 0
    voter_roles = set(reqs["voter_role_ids"])
    for m in interaction.guild.members:
        if voter_roles & {r.id for r in m.roles}:
            eligible_count += 1

    threshold = eligible_count // 2 + 1

    content = (f"📊 **Rank Up Vote**\n{member.mention} is requesting a promotion to **{next_rank_name}**.\n"
               f"Eligible voters: {eligible_count} | Majority needed: {threshold}")

    view = VoteView(message_id=0)
    vote_message = await channel.send(content, view=view)
    view.message_id = vote_message.id

    active_votes[vote_message.id] = {
        "guild_id": interaction.guild.id,
        "channel_id": channel.id,
        "user_id": member.id,
        "current_rank": current_rank,
        "next_rank": next_rank_name,
        "voter_role_ids": reqs["voter_role_ids"],
        "threshold": threshold,
        "yes": set(),
        "no": set(),
        "decided": False
    }

    await interaction.response.send_message(
        f"Your rank up request has been submitted for a vote in {channel.mention}.", ephemeral=True
    )

# ============================================================
# WEB SERVER (UPTIMEROBOT)
# ============================================================

app = Flask(__name__)

@app.route("/")
def home():
    return "Bot läuft!"

def run_web():
    app.run(host="0.0.0.0", port=8080)

def keep_alive():
    t = Thread(target=run_web)
    t.daemon = True
    t.start()

# ============================================================
# READY
# ============================================================

@bot.event
async def on_ready():
    print(f"Eingeloggt als {bot.user}")
    try:
        synced = await bot.tree.sync()
        print(f"{len(synced)} Slash-Commands synchronisiert")
    except Exception as e:
        print(e)

keep_alive()
bot.run("MTUzMjEzNzQxNTA3NzEzNDQyNw.GRDSw7.S4tL7sJahr29ai72G1DPsp_1HgAuYgfQkPDd5c")