export function EmptyState({ title, description, action = null }) {
  return (
    <div className="empty-state">
      <h3 style={{ margin: "0 0 8px", color: "var(--text-primary)", fontSize: 16 }}>{title}</h3>
      {description && <p style={{ margin: "0 0 16px", fontSize: 14 }}>{description}</p>}
      {action}
    </div>
  );
}
