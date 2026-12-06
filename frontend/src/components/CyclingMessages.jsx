import { useEffect, useState } from 'react';

export default function CyclingMessages({ messages, interval = 3000 }) {
  const [index, setIndex] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setIndex((prev) => (prev + 1) % messages.length);
    }, interval);
    return () => clearInterval(timer);
  }, [messages, interval]);

  return <span className="cycling-messages">{messages[index % messages.length]}</span>;
}
