/** God mode's current step, in words for the Stage (Stage layout and steps design).
 *  The driver reports only the tool and the `project` argument it named; a project is shown
 *  only when it is one of the open projects, and then by its own name, so text an injected
 *  chat put into an argument never reaches the screen. */
export interface DriverStep { tool: string; project: string | null }
export interface OpenProject { id: string; name: string }

// [with the project, without it]
const WORDS: Record<string, readonly [string, string]> = {
  list_projects: ["Looking at your projects", "Looking at your projects"],
  list_chats: ["Listing chats in {p}", "Listing chats"],
  search_chats: ["Searching chats", "Searching chats"],
  chat_summary: ["Reading a chat in {p}", "Reading a chat"],
  read_chat: ["Reading a chat in {p}", "Reading a chat"],
  start_chat: ["Starting a chat in {p}", "Starting a chat"],
  send_to_chat: ["Sending to {p}", "Sending a message"],
  stop_chat: ["Stopping a chat in {p}", "Stopping a chat"],
  open_chat: ["Opening a chat in {p}", "Opening a chat"],
  set_announcements: ["Changing updates", "Changing updates"],
};

export function stepText(step: DriverStep | null | undefined, projects: readonly OpenProject[]): string {
  if (!step) return "";
  const wanted = step.project?.trim().toLowerCase();
  const named = wanted ? projects.find(project => project.id === step.project || project.name.toLowerCase() === wanted) : undefined;
  const [withProject, without] = WORDS[step.tool] ?? ["Working", "Working"];
  return `${named ? withProject.replace("{p}", named.name) : without}…`;
}
