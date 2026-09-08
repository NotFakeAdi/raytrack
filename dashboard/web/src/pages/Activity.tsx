import ActivityFeed from "../components/ActivityFeed";

export default function Activity() {
  return (
    <>
      <div className="page-head">
        <h1>Activity</h1>
        <span className="sub">
          everything the bot has done in the last 24 hours
        </span>
      </div>
      <ActivityFeed limit={120} interval={6} title="All events" />
    </>
  );
}
