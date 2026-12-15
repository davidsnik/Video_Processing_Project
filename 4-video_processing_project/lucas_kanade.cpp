// In this file a first attempt at streaming video processing using the Lucas-Kanade optical flow algorithm is implemented. The code is designed to process video frames in a streaming manner, computing the direction of motion between consecutive frames and drawing arrows to visualize the motion.

#include <stdint.h>
#include <hls_stream.h>
#include <ap_axi_sdata.h>
#include <cstdlib>
#include <ctime>

#define WIDTH 1280
#define HEIGHT 720
#define W4 (WIDTH >> 2)
#define H4 (HEIGHT >> 2)

#define GR(v) ((v)&0xFF)
#define GG(v) (((v)&0xFF00)>>8)
#define GB(v) (((v)&0xFF0000)>>16)
#define SR(v) ((v)&0xFF)
#define SG(v) (((v)&0xFF)<<8)
#define SB(v) (((v)&0xFF)<<16)

#define ARROW SR(0xFF) // red

typedef ap_axiu<32,1,1,1> pixel_data;
typedef hls::stream<pixel_data> pixel_stream;

static inline uint8_t encode_flow(double u)      // u in low-res pixels, already sign-corrected
{
    const double SCALE = 16.0;                   // 16 codes per pixel -> range is -8 .. +7.94 px
    double t = 128.0 + SCALE * u;                // 128 means zero motion
    if (t < 0.0)   t = 0.0;                      // saturate instead of wrapping around
    if (t > 255.0) t = 255.0;
    return static_cast<uint8_t>(t + 0.5);        // round to nearest; t is non-negative, so this is safe
}

bool is_line_pixel(int x0, int y0, int x1, int y1, uint8_t x, uint8_t y)
{
	int dx = x1 - x0;
	int dy = y1 - y0;
	int px = static_cast<int>(x) - x0;
	int py = static_cast<int>(y) - y0;
	int length_squared = dx * dx + dy * dy;

	if (length_squared == 0)
		return px == 0 && py == 0;

	int dot = px * dx + py * dy;
	if (dot < 0 || dot > length_squared)
		return false;

	int cross = px * dy - py * dx;
	if (cross < 0)
		cross = -cross;

	int abs_dx = dx < 0 ? -dx : dx;
	int abs_dy = dy < 0 ? -dy : dy;
	int major_axis = abs_dx > abs_dy ? abs_dx : abs_dy;

	return 2 * cross <= major_axis;
}

bool is_arrow_pixel(uint8_t off_x, uint8_t off_y, uint8_t x, uint8_t y)
{
	int8_t dx = static_cast<int>(off_x) - 16; // arrow direction x, ranges from -16 to 15
	int8_t dy = static_cast<int>(off_y) - 16; // arrow direction y, ranges from -16 to 15
	int8_t abs_dx = dx < 0 ? -dx : dx; // absolute value of dx, rages from 0 to 16
	int8_t abs_dy = dy < 0 ? -dy : dy; // absolute value of dy, ranges from 0 to 16
	int8_t major = abs_dx > abs_dy ? abs_dx : abs_dy;

	if (major == 0)
		return false; // no direction, no arrow

	int8_t head_length = major < 5 ? major : 5; // length of the arrow head, ranges from 0 to 3
	int8_t half_width = head_length >> 1; // half width of the arrow head, ranges from 0 to 1

	int wing1_x = off_x - (head_length * dx + half_width * dy) / major;
	int wing1_y = off_y - (head_length * dy - half_width * dx) / major;
	int wing2_x = off_x - (head_length * dx - half_width * dy) / major;
	int wing2_y = off_y - (head_length * dy + half_width * dx) / major;

	return is_line_pixel(16, 16, off_x, off_y, x, y) ||
		is_line_pixel(off_x, off_y, wing1_x, wing1_y, x, y) ||
		is_line_pixel(off_x, off_y, wing2_x, wing2_y, x, y);
}




bool gray_scale(pixel_data p_in, uint8_t prev_frame[WIDTH/4][HEIGHT/4])
{
#pragma HLS INTERFACE ap_ctrl_none port=return
#pragma HLS INTERFACE s_axilite port=p_in
#pragma HLS INTERFACE s_axilite port=prev_frame
#pragma HLS PIPELINE II=1

	static uint16_t x = 0;
	static uint16_t y = 0;
	static uint16_t gray_sums[WIDTH/4] = {};

	if (p_in.user)
	{
		x = y = 0;
		for (int i = 0; i < WIDTH/4; i++)
			gray_sums[i] = 0;
	}

	uint32_t current_pixel = p_in.data;
	uint16_t gray_value = (77 * 	GR(current_pixel) + 150 * GG(current_pixel) + 29 * GB(current_pixel)) >> 8; // Using the formula for luminance to compute gray value
	uint16_t block_x = x >> 2; // Divide by 4 to get the block index
	uint16_t block_y = y >> 2; // Divide by 4 to get the block index
	gray_sums[block_x] += gray_value;
	if ((x & 3) == 3 && (y & 3) == 3)
	{
		prev_frame[block_x][block_y] = (gray_sums[block_x] + 8) >> 4;
		gray_sums[block_x] = 0;
	}

	bool frame_complete = p_in.last && y == HEIGHT - 1;
	if (p_in.last)
	{
		x = 0;
		y++;
	}
	else
		x++;

	return frame_complete;
}

void comp_dir_map(uint8_t prev_frame[WIDTH/4][HEIGHT/4], uint8_t curr_frame[WIDTH/4][HEIGHT/4], uint8_t dir_map[WIDTH/32][(HEIGHT+31)/32][2])
{
#pragma HLS INTERFACE s_axilite port=prev_frame
#pragma HLS INTERFACE s_axilite port=curr_frame
#pragma HLS INTERFACE s_axilite port=dir_map

	#define DET_MIN 10000
	#define TRACE_MIN 10
	// Compute in 5x5 blocks to reduce noise and improve accuracy
	for (int i = 4; i < W4 - 3; i+=8)
	{
		for (int j = 4; j < H4 - 3; j+=8)
		{
			int32_t Gxx = 0, Gxy = 0, Gyy = 0, bx = 0, by = 0;

			for (int k = -2; k <= 2; k++)
			{
				for (int l = -2; l <= 2; l++)
				{
					int x = i + k, y = j + l;
					
					int Ix = prev_frame[x+1][y] - prev_frame[x-1][y]; // Intensity difference
					int Iy = prev_frame[x][y+1] - prev_frame[x][y-1]; // Intensity difference
					int It = curr_frame[x][y] - prev_frame[x][y]; // Intensity difference

					Gxx += Ix * Ix;
					Gxy += Ix * Iy;
					Gyy += Iy * Iy;
					bx += Ix * It;
					by += Iy * It;
				}
			}
			
			int64_t det = (int64_t)Gxx * Gyy - (int64_t)Gxy * Gxy;
			if (det < DET_MIN || (Gxx + Gyy) < TRACE_MIN)
			{
				dir_map[i >> 3][j >> 3][0] = 128; // No motion in x-direction
				dir_map[i >> 3][j >> 3][1] = 128; // No motion in y-direction
				continue;
			}

			double u = (((double)Gyy * bx - (double)Gxy * by) / det) * -8.0;
			double v = (((double)Gxx * by - (double)Gxy * bx) / det) * -8.0;

			// Store the direction of motion for the current 32x32 block
			dir_map[i >> 3][j >> 3][0] = encode_flow(u); // x-direction
			dir_map[i >> 3][j >> 3][1] = encode_flow(v); // y-direction
		}
	}
}



void draw_arrows(pixel_data p_in, pixel_stream &dst, uint8_t dir_map[WIDTH/32][(HEIGHT+31)/32][2])
{
	#pragma HLS INTERFACE ap_ctrl_none port=return
	#pragma HLS INTERFACE s_axilite port=p_in
	#pragma HLS INTERFACE axis port=&dst
	#pragma HLS INTERFACE s_axilite port=dir_map

	// Data to be stored across 'function calls'
	static uint16_t x = 0;
	static uint16_t y = 0;

	pixel_data p_out = p_in; // Initialize output pixel data to input pixel data
	// Reset X and Y counters on user signal
	if (p_in.user)
		x = y = 0;

	// Get the direction of motion for the current 32x32 block
	uint16_t block_x = x >> 5; // Divide by 32 to get the block index
	uint16_t block_y = y >> 5; // Divide by 32 to get the block index
	uint8_t dir_x = dir_map[block_x][block_y][0];
	uint8_t dir_y = dir_map[block_x][block_y][1];

	// Compute the location of the arrow in the current 32x32 block based on the direction of motion
	uint8_t off_x = (dir_x) >> 3;
	uint8_t off_y = (dir_y) >> 3;
	if (is_arrow_pixel(off_x, off_y, x & 31, y & 31) && dir_x != 0 && dir_y != 0)
	{
		p_out.data = ARROW; // Set the output pixel data to red if it is an arrow pixel
	}

	// Write pixel to destination
	dst << p_out;


	// Increment X and Y counters
	if (p_in.last)
	{
		x = 0;
		y++;
	}
	else
		x++;
	
}



void stream (pixel_stream &src, pixel_stream &dst, int frame)
{	
	static uint8_t frame_a[WIDTH/4][HEIGHT/4] = {};
	static uint8_t frame_b[WIDTH/4][HEIGHT/4] = {};
	static uint8_t dir_map[WIDTH/32][(HEIGHT+31)/32][2] = {};
	static bool write_to_a = true;
	static bool have_previous_frame = false;
	static bool motion_ready = false;

	pixel_data p_in;
	src >> p_in;

	bool frame_complete = write_to_a
		? gray_scale(p_in, frame_a)
		: gray_scale(p_in, frame_b);

	if (motion_ready)
		draw_arrows(p_in, dst, dir_map);
	else
		dst << p_in; // If the frame is not valid, just pass the input pixel to the output stream

	if (frame_complete)
	{
		if (have_previous_frame)
		{
			if (write_to_a)
				comp_dir_map(frame_b, frame_a, dir_map);
			else
				comp_dir_map(frame_a, frame_b, dir_map);
			motion_ready = true;
		}
		else
		{
			have_previous_frame = true;
		}
		// // Print dir_map to the console for debugging
		// for (int i = 0; i < WIDTH/32; i++)
		// {
		// 	for (int j = 0; j < (HEIGHT+31)/32; j++)
		// 	{
		// 		printf("dir_map[%d][%d] = (%d, %d)\n", i, j, dir_map[i][j][0], dir_map[i][j][1]);
		// 	}
		// }

		write_to_a = !write_to_a;
	}
}
