"""
Creates the Masters collection (text details only - NO images are bundled).

All artists below died more than 70 years ago, so their works are in the public domain. For each work, open
"source_url" (a Wikimedia Commons search link), check the licence on the file page, download the image and
upload it in the panel (Masters Collection -> Artworks). Until you do, a styled text card is shown instead.
"""
from urllib.parse import quote_plus

from django.core.management.base import BaseCommand

from artapp.models import MasterArtist, MasterArtwork

PD = 'Public domain (artist died more than 70 years ago) - check the licence on the source page'

MASTERS = [
    {
        'name': 'Vincent van Gogh', 'born': 1853, 'died': 1890, 'nationality': 'Dutch',
        'bio': 'Post-Impressionist painter known for bold colour and expressive brushwork. He produced around 2,000 artworks, most of them in the last decade of his life.',
        'works': [
            ('The Starry Night', '1889', 'Oil on canvas', 'The Museum of Modern Art, New York', 'A swirling night sky over a quiet village, painted from memory while he was at the asylum in Saint-Remy.'),
            ('Cafe Terrace at Night', '1888', 'Oil on canvas', 'Kroller-Muller Museum, Otterlo', 'A lit cafe terrace in Arles under a starry sky - his first painting with a starry background.'),
            ('The Bedroom', '1888', 'Oil on canvas', 'Van Gogh Museum, Amsterdam', 'His bedroom in the Yellow House in Arles, painted in flat, bright colours. He made three versions.'),
        ],
    },
    {
        'name': 'Claude Monet', 'born': 1840, 'died': 1926, 'nationality': 'French',
        'bio': 'Founder of French Impressionism. His painting "Impression, Sunrise" gave the movement its name.',
        'works': [
            ('Impression, Sunrise', '1872', 'Oil on canvas', 'Musee Marmottan Monet, Paris', 'The harbour of Le Havre at dawn - the painting that gave Impressionism its name.'),
            ('Woman with a Parasol - Madame Monet and Her Son', '1875', 'Oil on canvas', 'National Gallery of Art, Washington', 'Monet\'s wife Camille and their son Jean on a windy hillside.'),
        ],
    },
    {
        'name': 'Johannes Vermeer', 'born': 1632, 'died': 1675, 'nationality': 'Dutch',
        'bio': 'Dutch Golden Age painter famous for quiet domestic scenes and his masterful treatment of light.',
        'works': [
            ('Girl with a Pearl Earring', 'c. 1665', 'Oil on canvas', 'Mauritshuis, The Hague', 'A "tronie" - a study of a face rather than a portrait of a specific sitter.'),
            ('The Milkmaid', 'c. 1657-1658', 'Oil on canvas', 'Rijksmuseum, Amsterdam', 'A kitchen maid pouring milk, celebrated for its still-life detail and daylight.'),
        ],
    },
    {
        'name': 'Katsushika Hokusai', 'born': 1760, 'died': 1849, 'nationality': 'Japanese',
        'bio': 'Ukiyo-e artist and printmaker of the Edo period, best known for the series "Thirty-six Views of Mount Fuji".',
        'works': [
            ('The Great Wave off Kanagawa', 'c. 1831', 'Woodblock print, ink and colour on paper', 'Many impressions exist, e.g. The Metropolitan Museum of Art', 'The most famous Japanese print: a huge wave about to fall on fishing boats, with Mount Fuji in the distance.'),
        ],
    },
    {
        'name': 'Gustav Klimt', 'born': 1862, 'died': 1918, 'nationality': 'Austrian',
        'bio': 'Leading figure of the Vienna Secession, known for ornate, gold-rich paintings.',
        'works': [
            ('The Kiss', '1907-1908', 'Oil and gold leaf on canvas', 'Osterreichische Galerie Belvedere, Vienna', 'A couple embracing, wrapped in patterned golden robes - the high point of his "Golden Period".'),
        ],
    },
    {
        'name': 'Leonardo da Vinci', 'born': 1452, 'died': 1519, 'nationality': 'Italian',
        'bio': 'Painter, scientist and inventor of the Italian High Renaissance.',
        'works': [
            ('Mona Lisa', 'c. 1503-1519', 'Oil on poplar panel', 'Musee du Louvre, Paris', 'Probably the most famous portrait in the world, known for the subtle smile and soft "sfumato" shading.'),
        ],
    },
    {
        'name': 'Raja Ravi Varma', 'born': 1848, 'died': 1906, 'nationality': 'Indian',
        'bio': 'Celebrated Indian painter who combined European academic realism with Indian mythological themes and made art widely available through oleograph prints.',
        'works': [
            ('Galaxy of Musicians', 'c. 1889', 'Oil on canvas', 'Maharaja Fateh Singh Museum, Vadodara', 'Women from different regions of India playing different traditional instruments.'),
            ('Hamsa Damayanti', '1899', 'Oil on canvas', '', 'Damayanti listens to the swan carry a message from King Nala.'),
        ],
    },
    {
        'name': 'Amrita Sher-Gil', 'born': 1913, 'died': 1941, 'nationality': 'Indian-Hungarian',
        'bio': 'A pioneer of modern Indian painting, she blended European training with Indian subjects and colours. Her work is counted among India\'s national art treasures.',
        'works': [
            ('Three Girls', '1935', 'Oil on canvas', 'National Gallery of Modern Art, New Delhi', 'Three young women in quiet conversation, painted soon after her return to India.'),
            ('Bride\'s Toilet', '1937', 'Oil on canvas', 'National Gallery of Modern Art, New Delhi', 'Part of her South Indian trilogy, inspired by the Ajanta murals and Indian miniature painting.'),
        ],
    },
    {
        'name': 'Abanindranath Tagore', 'born': 1871, 'died': 1951, 'nationality': 'Indian',
        'bio': 'Founder of the Bengal School of Art and a leader of the Indian art revival movement.',
        'works': [
            ('Bharat Mata', '1905', 'Watercolour wash on paper', '', 'Mother India shown as a saffron-robed woman holding a book, sheaves of rice, a cloth and a rosary.'),
        ],
    },
]


class Command(BaseCommand):
    help = 'Create the Masters collection records (no images). Safe to run more than once.'

    def handle(self, *args, **options):
        made_artists = made_works = 0
        for m in MASTERS:
            artist, created = MasterArtist.objects.get_or_create(
                name=m['name'],
                defaults={'born_year': m['born'], 'died_year': m['died'], 'nationality': m['nationality'], 'bio': m['bio']})
            made_artists += created
            for title, year, medium, museum, desc in m['works']:
                search = 'https://commons.wikimedia.org/w/index.php?search=' + quote_plus(f'{title} {m["name"]}')
                _, was_created = MasterArtwork.objects.get_or_create(
                    master=artist, title=title,
                    defaults={'year_text': year, 'medium': medium, 'museum': museum, 'description': desc,
                              'source_name': 'Wikimedia Commons (search)', 'source_url': search, 'license_note': PD})
                made_works += was_created
        self.stdout.write(self.style.SUCCESS(
            f'{made_artists} master(s) and {made_works} work(s) created. Upload the images from the panel.'))
