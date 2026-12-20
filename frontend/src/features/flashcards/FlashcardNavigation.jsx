import React from 'react';
import { ArrowLeft, ArrowRight, Flag } from 'lucide-react';
import Button from '@/components/ui/Button';
import CardNavigator from './CardNavigator';

/**
 * Deck movement and compact position indicator.
 */
export default function FlashcardNavigation({ index, total, marks, onPrev, onNext, onJump }) {
  const isLast = index >= total - 1;

  return (
    <div className="fc-deck-navigation">
      <Button variant="outline" size="md" icon={ArrowLeft} onClick={onPrev} disabled={index === 0}>
        Previous Card
      </Button>
      <CardNavigator total={total} currentIndex={index} marks={marks} onJump={onJump} />
      <Button variant="primary" size="md" icon={isLast ? Flag : ArrowRight} iconPosition="right" onClick={onNext}>
        {isLast ? 'Finish' : 'Next Card'}
      </Button>
    </div>
  );
}
